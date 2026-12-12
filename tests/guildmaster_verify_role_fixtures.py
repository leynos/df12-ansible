r"""Provide a real-Ansible fixture for guildmaster verification tests.

The production `verify.yml` runs in an isolated collection whose `systemctl`
and `journalctl` are scripted, read-only doubles. Each double records its
arguments and answers from a sequence that repeats its last entry, so a test
can vary evidence between retries without letting the verifier touch the
developer's services or journal.

Examples
--------
>>> evidence = Evidence(shows=(show("a1b2"),))
>>> evidence.shows[0].endswith("InvocationID=a1b2\n")
True
"""

from __future__ import annotations

import dataclasses
import pathlib
import shutil
import typing as typ

from ansible_runner import interface
from guildmaster_command_doubles import (
    MAIN_PID,
    Answers,
    commands,
    install,
    spawn_daemon,
    vacant_pid,
)
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from guildmaster_runner_events import RunnerEvent
    from role_harness import RoleResult

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE_TASKS = (
    REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/roles/guildmaster/tasks"
)
ROLE_MODULE_UTILS = (
    REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/plugins/module_utils"
)
ROLE_MODULES = (
    REPO_ROOT / "ansible/ansible_collections/df12/buildlimits/plugins/modules"
)

ACTIVE = "active"
FAILED = "failed"


def show(
    invocation: str = "a1b2c3d4",
    *,
    active_state: str = ACTIVE,
    main_pid: str = MAIN_PID,
    exit_status: str = "0",
) -> str:
    """Build one ``systemctl show`` answer for the guildmaster unit.

    Parameters
    ----------
    invocation : str
        The unit's ``InvocationID``; empty when it reports none.
    active_state : str
        The unit's ``ActiveState``.
    main_pid : str
        The unit's ``MainPID``.
    exit_status : str
        The unit's ``ExecMainStatus``.

    Returns
    -------
    str
        ``KEY=VALUE`` lines in the order the module requests them.
    """
    sub_state = {ACTIVE: "running", "activating": "start"}.get(active_state, "dead")
    return (
        f"ActiveState={active_state}\nSubState={sub_state}\nResult=success\n"
        f"ExecMainStatus={exit_status}\nMainPID={main_pid}\n"
        f"InvocationID={invocation}\n"
    )


@dataclasses.dataclass(frozen=True, slots=True)
class Evidence:
    """Scripted command answers for one simulated verification run.

    Parameters
    ----------
    shows : tuple[str, ...]
        ``systemctl show`` answers in call order; the last repeats.
    show_rcs : tuple[int, ...]
        Return codes paired with *shows*, repeating the last. An empty tuple
        means every read succeeds.
    journals : dict[str, tuple[str, ...]]
        Journal answers keyed by invocation ID, in call order; the last entry
        for an invocation repeats. An unlisted invocation reads as empty.
    journal_rcs : tuple[int, ...]
        Return codes for successive journal calls, repeating the last.
    daemon_argv : tuple[str, ...] | None
        Arguments of the process reported as the unit's ``MainPID``, or
        ``None`` when that process no longer exists.
    """

    shows: tuple[str, ...] = (show(),)
    show_rcs: tuple[int, ...] = ()
    journals: dict[str, tuple[str, ...]] = dataclasses.field(default_factory=dict)
    journal_rcs: tuple[int, ...] = ()
    daemon_argv: tuple[str, ...] | None = ("--tokens=3",)


@dataclasses.dataclass(frozen=True, slots=True)
class Verification:
    """An isolated verification run and everything it observed.

    Attributes
    ----------
    harness : RoleHarness
        Harness that runs only the production verification tasks.
    events : list[RunnerEvent]
        Ordered Ansible runner events captured from the run.
    command_log : pathlib.Path
        JSON lines recording each command the doubles received.
    sentinel : pathlib.Path
        File the fixture creates only if verification continues past the
        verified task.
    bin_dir : pathlib.Path
        Directory holding the scripted command doubles.
    """

    harness: RoleHarness
    events: list[RunnerEvent]
    command_log: pathlib.Path
    sentinel: pathlib.Path
    bin_dir: pathlib.Path

    def variables(
        self, *, tokens: int = 3, start_timeout: int = 0
    ) -> dict[str, object]:
        """Build the role variables for one run.

        Parameters
        ----------
        tokens : int
            The configured pool capacity, which verification expects.
        start_timeout : int
            Seconds the role may wait for the capacity line. One second gives
            a single retry, which bounds a failure case to one delay.

        Returns
        -------
        dict[str, object]
            Variables the isolated role reads.
        """
        return {
            "guildmaster_fixture_bin": str(self.bin_dir),
            "guildmaster_start_timeout": start_timeout,
            "guildmaster_tokens": tokens,
            "guildmaster_continuation_sentinel": str(self.sentinel),
        }

    def run(self, *, tokens: int = 3, start_timeout: int = 0) -> RoleResult:
        """Converge the isolated role and return its domain result.

        Parameters
        ----------
        tokens : int
            The configured pool capacity, which verification expects.
        start_timeout : int
            Seconds the role may wait for the capacity line.

        Returns
        -------
        RoleResult
            Task counts and failure reasons for the run.
        """
        return self.harness.converge(
            self.variables(tokens=tokens, start_timeout=start_timeout)
        )

    def commands(self) -> list[list[str]]:
        """Read the recorded commands in call order.

        Returns
        -------
        list[list[str]]
            Each command's executable name followed by its arguments.
        """
        return commands(self.command_log)


def verification_case(tmp_path: pathlib.Path, evidence: Evidence) -> Verification:
    """Create an isolated collection that runs the production verify tasks.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory for the collection, doubles and runner state.
    evidence : Evidence
        Scripted answers for the command doubles.

    Returns
    -------
    Verification
        The harness and its observation files.
    """
    collections = tmp_path / "ansible_collections"
    tasks = collections / "dev_env_rocky_tests/role_harness/roles/guildmaster/tasks"
    tasks.mkdir(parents=True)
    shutil.copy2(ROLE_TASKS / "verify.yml", tasks / "verify.yml")
    modules = collections / "df12/buildlimits/plugins/modules"
    modules.mkdir(parents=True)
    shutil.copy2(ROLE_MODULES / "guildmaster_info.py", modules / "guildmaster_info.py")
    # The module imports the collection's query error, parser, pool reader and
    # runner, so expose the shipped module_utils unchanged.
    (collections / "df12/buildlimits/plugins/module_utils").symlink_to(
        ROLE_MODULE_UTILS
    )
    sentinel = tmp_path / "verification-continued"
    (tasks / "main.yml").write_text(_verification_playbook(sentinel), encoding="utf-8")
    command_log = tmp_path / "commands.jsonl"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    install(bin_dir, _answers(evidence), command_log)
    events: list[RunnerEvent] = []

    def runner_run(**arguments: object) -> object:
        """Capture ordered Ansible events and run the real runner.

        Returns
        -------
        object
            The real Ansible Runner result.
        """

        def record_event(event: RunnerEvent) -> bool:
            """Append one runner event to the captured sequence.

            Returns
            -------
            bool
                Whether the runner should keep handling events.
            """
            events.append(event)
            return True

        arguments["event_handler"] = record_event
        return interface.run(**arguments)

    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.guildmaster",
        config=RoleHarnessConfig(
            collections_path=collections,
            repo_root=tmp_path,
            runner_run=typ.cast("typ.Any", runner_run),
        ),
    )
    return Verification(
        harness=harness,
        events=events,
        command_log=command_log,
        sentinel=sentinel,
        bin_dir=bin_dir,
    )


def _verification_playbook(sentinel: pathlib.Path) -> str:
    """Render the role's entry tasks around the production verification file.

    Returns
    -------
    str
        YAML text whose first task runs the production verification file with
        the fixture's command directory first on `PATH`, and whose second task
        records that verification continued.
    """
    return (
        "---\n"
        "- name: Verify the production guildmaster pool\n"
        "  ansible.builtin.import_tasks: verify.yml\n"
        "  environment:\n"
        '    PATH: "{{ guildmaster_fixture_bin }}:/usr/bin:/bin"\n'
        "- name: Record that verification continued\n"
        "  ansible.builtin.file:\n"
        '    path: "{{ guildmaster_continuation_sentinel }}"\n'
        "    state: touch\n"
        "    mode: '0600'\n"
        "  changed_when: false\n"
    )


def _answers(evidence: Evidence) -> Answers:
    """Translate one scripted evidence set into the doubles' answers.

    Returns
    -------
    Answers
        The same answers in the shape the renderer expects, with the unit's
        ``MainPID`` naming the process the evidence describes.
    """
    pid = (
        vacant_pid()
        if evidence.daemon_argv is None
        else spawn_daemon(evidence.daemon_argv)
    )
    return Answers(
        shows=tuple(text.replace(MAIN_PID, str(pid)) for text in evidence.shows),
        journals=evidence.journals,
        show_rcs=evidence.show_rcs,
        journal_rcs=evidence.journal_rcs,
    )
