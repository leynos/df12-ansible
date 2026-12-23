"""Models and event helpers for the admission credential preflight tests.

The production `credentials.yml` runs as the owner and refuses a manager whose
process credentials lack the device group. These fixtures import that file into
a disposable collection, answer the manager query from a scripted systemd
substitute, and record which tasks ran, so a test can assert that the refusal
comes before any unit is installed or started.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from role_harness import RoleHarness
    from role_harness.runner_models import RoleResult

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
CREDENTIALS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/buildlimits/roles/admission/tasks"
    / "credentials.yml"
)
CLIENT_UID = 4242
GUILD_GID = 990
RESULT_EVENTS = frozenset({"runner_on_ok", "runner_on_skipped", "runner_on_failed"})
TASK_REFUSE = "Require the running user manager to hold the device group"
TASK_READ = "Observe the manager's process and credentials"
TASK_UNREADY = "Report the manager that never answered"
TASK_GROUP = "Require the governing group to exist now"
# Hang guard only: the substitute answers at once, so its time tracks machine load
HANG_GUARD_SECONDS = 60


@dataclasses.dataclass(slots=True)
class CredentialScenario:
    """Scripted answers for one preflight run.

    Attributes
    ----------
    manager_pid:
        The manager's main process identifier; 0 means it is not running.
    gid_fields:
        The four ``Gid:`` fields the manager's status entry reports.
    groups:
        The supplementary groups the manager's status entry reports.
    manager_state:
        What ``systemctl --user is-system-running`` reports.
    state_sequence:
        Successive reports for that query, consumed one per attempt; the last
        repeats.
    group_present:
        Whether the host reports the device group in its group database.
    readiness_delay_seconds:
        How long the readiness query sleeps before it answers.
    """

    manager_pid: int = 812
    gid_fields: tuple[int, int, int, int] = (4242, 4242, 4242, 4242)
    groups: tuple[int, ...] = (4242,)
    manager_state: str = "running"
    state_sequence: tuple[str, ...] = ()
    group_present: bool = True
    readiness_delay_seconds: int = 0


@dataclasses.dataclass(slots=True)
class CredentialCase:
    """A runnable preflight case and its observation files."""

    harness: RoleHarness
    root: pathlib.Path
    scenario_path: pathlib.Path
    attempts_path: pathlib.Path
    calls_path: pathlib.Path
    proc_root: pathlib.Path
    sentinel: pathlib.Path
    events: list[dict[str, object]]

    def mutating_calls(self) -> list[list[str]]:
        """Return the systemctl calls that would change a unit's state.

        Returns
        -------
        list[list[str]]
            Argument vectors for restart, start, stop, enable or disable.
        """
        recorded = self.calls_path.read_text(encoding="utf-8").splitlines()
        return [
            typ.cast("list[str]", entry["argv"])
            for entry in map(json.loads, recorded)
            if entry["mutating"]
        ]

    def run(
        self,
        scenario: CredentialScenario,
        *,
        ready_retries: int = 3,
        ready_timeout: int = HANG_GUARD_SECONDS,
    ) -> RoleResult:
        """Run the production preflight under one scenario.

        Parameters
        ----------
        scenario
            The scripted manager and host answers.
        ready_retries
            The role's readiness retry budget.
        ready_timeout
            The role's bound on each manager command, in seconds.

        Returns
        -------
        object
            The harness's domain result.
        """
        self.scenario_path.write_text(
            json.dumps({
                "manager_pid": scenario.manager_pid,
                "gid_fields": list(scenario.gid_fields),
                "groups": list(scenario.groups),
                "manager_state": scenario.manager_state,
                "state_sequence": list(scenario.state_sequence),
                "group_present": scenario.group_present,
                "readiness_delay_seconds": scenario.readiness_delay_seconds,
            }),
            encoding="utf-8",
        )
        self.events.clear()
        self.attempts_path.unlink(missing_ok=True)
        self.calls_path.write_text("", encoding="utf-8")
        self.sentinel.unlink(missing_ok=True)
        write_manager_status(self.proc_root, scenario)
        return self.harness.converge({
            "admission_uid": {"stdout": str(CLIENT_UID)},
            "admission_manager_pid": {
                "stdout": str(scenario.manager_pid) if scenario.manager_pid else "0"
            },
            "admission_proc_root": str(self.proc_root),
            "admission_device_group": "guild",
            "admission_device": "/dev/guild",
            "admission_manager_ready_retries": ready_retries,
            "admission_manager_ready_delay": 0,
            "admission_manager_ready_timeout": ready_timeout,
        })


def write_manager_status(proc_root: pathlib.Path, scenario: CredentialScenario) -> None:
    """Write the manager's proc status entry.

    Parameters
    ----------
    proc_root
        The proc tree the module reads.
    scenario
        The scripted credentials to render.
    """
    pid = scenario.manager_pid or 1
    status_dir = proc_root / str(pid)
    status_dir.mkdir(parents=True, exist_ok=True)
    gid_fields = "\t".join(str(value) for value in scenario.gid_fields)
    groups = " ".join(str(value) for value in scenario.groups)
    status_dir.joinpath("status").write_text(
        f"Name:\tsystemd\nGid:\t{gid_fields}\nGroups:\t{groups} \n",
        encoding="utf-8",
    )


def task_names(
    events: cabc.Iterable[dict[str, object]],
) -> list[str]:
    """Return the result-task names in reported order.

    Parameters
    ----------
    events
        Runner events to inspect.

    Returns
    -------
    list[str]
        One name per result event.
    """
    names: list[str] = []
    for event in events:
        if event.get("event") not in RESULT_EVENTS:
            continue
        data = typ.cast("dict[str, object]", event.get("event_data", {}))
        name = data.get("task")
        if isinstance(name, str):
            names.append(name)
    return names


def failure_message(events: cabc.Iterable[dict[str, object]], task: str) -> str:
    """Return the message a named task failed with.

    Parameters
    ----------
    events
        Runner events to inspect.
    task
        The task name to look for.

    Returns
    -------
    str
        The failure's ``msg``, or an empty string.
    """
    for event in events:
        if event.get("event") != "runner_on_failed":
            continue
        data = typ.cast("dict[str, object]", event.get("event_data", {}))
        if data.get("task") != task:
            continue
        result = typ.cast("dict[str, object]", data.get("res", {}))
        message = result.get("msg", "")
        return message if isinstance(message, str) else str(message)
    return ""
