"""Shared scaffolding for the archive-timer retirement tests.

The stand-in ``systemctl`` answers the enablement, activity and manager probes
the production tasks make, and records every invocation. The timer and service
paths come from the production role so the tests cannot drift from it.
"""

from __future__ import annotations

import json
import os
import stat
import typing as typ

import yaml
from admission_package_install import ADMISSION_ROLE, role_defaults
from role_harness import RoleHarness, RoleHarnessConfig
from test_admission_install_check_mode import _event_files

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from role_harness import RoleResult

TIMER = "buildlimits-outcome-archive.timer"
SERVICE = "buildlimits-outcome-archive.service"
TIMER_TASKS = ADMISSION_ROLE / "tasks/archive_timer.yml"
MAIN_TASKS = ADMISSION_ROLE / "tasks/main.yml"

PGREP_STUB = """#!/usr/bin/env python3
import json
import pathlib
import sys

scenario = json.loads(pathlib.Path({scenario!r}).read_text())
raise SystemExit(scenario.get("manager_process_rc", 1))
"""

FAKE_SYSTEMCTL = """#!/usr/bin/env python3
import json
import pathlib
import sys

arguments = sys.argv[1:]
with pathlib.Path({log!r}).open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(arguments) + "\\n")
scenario = json.loads(pathlib.Path({scenario!r}).read_text())
counter = pathlib.Path({counter!r})
state_path = pathlib.Path({state!r})
stateful = scenario.get("stateful", False)
if stateful and state_path.exists():
    state = json.loads(state_path.read_text())
elif stateful:
    state = {{
        "enabled": scenario["enabled"],
        "active": scenario["active"],
        "service_active": scenario.get("service_active", scenario["active"]),
    }}
    state_path.write_text(json.dumps(state))
else:
    state = {{}}


def save():
    if stateful:
        state_path.write_text(json.dumps(state))


def enabled_rc(value):
    return 0 if value in ("enabled", "enabled-runtime") else 1


if "is-system-running" in arguments:
    manager = scenario.get("manager", "running")
    print(manager)
    raise SystemExit(
        scenario.get("manager_rc", 0 if manager == "running" else 1)
    )
if "is-enabled" in arguments:
    if stateful:
        print(state["enabled"])
        raise SystemExit(enabled_rc(state["enabled"]))
    if "-l" in arguments:
        print(scenario["enabled"])
        raise SystemExit(scenario["enabled_rc"])
    attempts = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(attempts + 1))
    values = scenario.get("enabled_sequence", [scenario["enabled"]])
    value = values[min(attempts, len(values) - 1)]
    rcs = scenario.get("enabled_rc_sequence")
    rc = rcs[min(attempts, len(rcs) - 1)] if rcs else (0 if value != "disabled" else 1)
    print(value)
    raise SystemExit(rc)
if "is-active" in arguments:
    if arguments[-1].endswith(".service"):
        if stateful:
            print(state["service_active"])
            raise SystemExit(0 if state["service_active"] == "active" else 3)
        print(scenario.get("service_active", scenario["active"]))
        raise SystemExit(scenario.get("service_active_rc", scenario["active_rc"]))
    if stateful:
        print(state["active"])
        raise SystemExit(0 if state["active"] == "active" else 3)
    print(scenario["active"])
    raise SystemExit(scenario["active_rc"])
if stateful and any(word in arguments for word in ("enable", "disable")):
    state["enabled"] = "disabled" if "disable" in arguments else "enabled"
    save()
    raise SystemExit(0)
if stateful and any(word in arguments for word in ("start", "stop")):
    key = "service_active" if arguments[-1].endswith(".service") else "active"
    state[key] = "active" if "start" in arguments else "inactive"
    save()
    raise SystemExit(0)
if "--property=NeedDaemonReload" in arguments:
    print(scenario.get("need_reload", ""))
    raise SystemExit(scenario.get("need_reload_rc", 0))
if "show" in arguments:
    print("LoadState=loaded")
    print("ActiveState=active")
    print("UnitFileState=enabled")
    print(
        "FragmentPath=" + scenario.get(
            "fragment", "/home/builder/.config/systemd/user/unit.timer"
        )
    )
raise SystemExit(0)
"""


def _harness(
    tmp_path: Path,
    scenario: cabc.Mapping[str, object],
    tasks: Path = TIMER_TASKS,
) -> tuple[RoleHarness, Path]:
    """Run production timer or unit tasks with a stand-in systemctl.

    Parameters
    ----------
    tmp_path : Path
        Directory for the harness, the commands and their records.
    scenario : collections.abc.Mapping[str, object]
        The answers the stand-in commands give.
    tasks : Path
        The production task file to run.

    Returns
    -------
    tuple[RoleHarness, Path]
        The harness and the file recording systemctl invocations.
    """
    collections = tmp_path / "ansible_collections"
    role = collections / "archive_timer_tests/contracts/roles/retirement"
    (role / "tasks").mkdir(parents=True, exist_ok=True)
    (role / "tasks/main.yml").write_text(
        yaml.safe_dump([
            {
                "name": "Run the production archive tasks",
                "ansible.builtin.include_tasks": str(tasks),
            }
        ]),
        encoding="utf-8",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    calls = tmp_path / "systemctl-calls.jsonl"
    counter = tmp_path / "systemctl-is-enabled"
    scenario_file = tmp_path / "scenario.json"
    scenario_file.write_text(json.dumps(scenario), encoding="utf-8")
    pgrep = bin_dir / "pgrep"
    pgrep.write_text(PGREP_STUB.format(scenario=str(scenario_file)), encoding="utf-8")
    pgrep.chmod(0o755)
    fake = bin_dir / "systemctl"
    state = tmp_path / "systemctl-state.json"
    fake.write_text(
        FAKE_SYSTEMCTL.format(
            log=str(calls),
            scenario=str(scenario_file),
            counter=str(counter),
            state=str(state),
        ),
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    harness = RoleHarness(
        tmp_path / "runner",
        "archive_timer_tests.contracts.retirement",
        config=RoleHarnessConfig(
            repo_root=tmp_path,
            collections_path=collections,
            extra_envvars={
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            },
        ),
    )
    return harness, calls


def _calls(path: Path) -> list[list[str]]:
    """Return the recorded systemctl argument lists.

    Returns
    -------
    list[list[str]]
        One argument list per recorded invocation.
    """
    if not path.exists():
        return []
    return [
        typ.cast("list[str]", json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def _task_messages(tmp_path: Path, task_name: str) -> list[str]:
    """Return the messages Ansible reported for one task in the harness run.

    Returns
    -------
    list[str]
        Each recorded message for the named task.
    """
    return [
        str(event.get("event_data", {}).get("res", {}).get("msg", ""))
        for path in _event_files(tmp_path / "runner")
        if (event := json.loads(path.read_text(encoding="utf-8"))).get("event")
        in {"runner_on_ok", "runner_on_failed"}
        and event.get("event_data", {}).get("task") == task_name
    ]


def _failed_tasks(tmp_path: Path) -> set[str]:
    """Return the task names Ansible reported as failed in the harness run.

    Returns
    -------
    set[str]
        The failed task names.
    """
    return {
        str(event.get("event_data", {}).get("task", ""))
        for path in _event_files(tmp_path / "runner")
        if (event := json.loads(path.read_text(encoding="utf-8"))).get("event")
        == "runner_on_failed"
    }


class Retirement(typ.NamedTuple):
    """The decision inputs for one retirement run."""

    archive_enabled: bool = False
    config_changed: bool = False
    enablement_link: bool = True
    manager_socket: str | None = None


def _link(home: Path, case: Retirement) -> None:
    """Create the enablement link an enabled timer would have."""
    if case.enablement_link:
        wants = home / ".config/systemd/user/timers.target.wants"
        wants.mkdir(parents=True, exist_ok=True)
        (wants / TIMER).symlink_to(f"../../{TIMER}")


def _variables(home: Path, case: Retirement) -> dict[str, object]:
    """Build the role variables for one retirement run.

    Returns
    -------
    dict[str, object]
        The role variables the harness passes.
    """
    variables: dict[str, object] = {
        **role_defaults(),
        "admission_home": str(home),
        "admission_cache_outcomes_archive_enabled": case.archive_enabled,
        "admission_supervisor_config_dry_run": {"changed": case.config_changed},
    }
    if case.manager_socket is not None:
        variables["admission_manager_socket"] = case.manager_socket
    return variables


def _retire(harness: RoleHarness, home: Path, case: Retirement) -> RoleResult:
    """Converge the retirement tasks with the decision inputs.

    Returns
    -------
    RoleResult
        The harness result for the retirement run.
    """
    _link(home, case)
    return harness.converge(_variables(home, case))


def _retire_check(harness: RoleHarness, home: Path, case: Retirement) -> RoleResult:
    """Run the retirement tasks in check mode with the decision inputs.

    Returns
    -------
    RoleResult
        The harness result for the check-mode run.
    """
    _link(home, case)
    return harness.check(_variables(home, case))
