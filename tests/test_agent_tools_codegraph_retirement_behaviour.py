"""Behaviour tests for retiring the user-scoped CodeGraph daemon unit.

ADR 008 ran the engine from the owner's user manager, which charged its
inotify watches to the owner. The dedicated engine replaces it, and the
owner-scoped ``codegraph_daemon.yml`` now exists only to remove the old unit.
These tests apply that entry point through the shared harness, with a fake
``systemctl`` on ``PATH``, and prove the order and scope of the retirement: the
unit stops before its files go, the user manager reloads, and nothing happens
when there is nothing to retire or when the run is a dry run.
"""

from pathlib import Path

from agent_tools_fake_systemctl import CODEGRAPH_UNIT
from conftest import REPO_ROOT
from test_agent_tools_service_utils import (
    AgentToolsRoleRunConfig,
    read_logged_argv,
    run_agent_tools_role,
)
from test_yaml_task_utils import iter_yaml_tasks, load_yaml_tasks

UNIT_PATH = Path(".config/systemd/user") / CODEGRAPH_UNIT
DROPIN_PATH = UNIT_PATH.with_name(f"{CODEGRAPH_UNIT}.d") / "resources.conf"
STOP_CALL = ["--user", "stop", CODEGRAPH_UNIT]
DISABLE_CALL = ["--user", "disable", CODEGRAPH_UNIT]
RETIREMENT_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/codegraph_daemon.yml"
)
RELOAD_CALL = ["--user", "daemon-reload"]


def _install_retired_unit(home_dir: Path) -> None:
    """Leave the files ADR 008's user unit left behind under *home_dir*."""
    for path, body in (
        (UNIT_PATH, "[Service]\nExecStart=/bin/true\n"),
        (DROPIN_PATH, "[Service]\nCPUWeight=25\n"),
    ):
        target = home_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")


def _retire(
    tmp_path: Path, home_dir: Path, *, check_mode: bool = False
) -> list[list[str]]:
    """Apply the retirement entry point and return its systemctl calls."""
    config = AgentToolsRoleRunConfig(
        tmp_path=tmp_path,
        home_dir=home_dir,
        role_tasks_from="codegraph_daemon.yml",
        check_mode=check_mode,
    )
    result = run_agent_tools_role(config)
    assert result.returncode == 0, result.stdout + result.stderr
    return read_logged_argv(tmp_path / "systemctl.jsonl")


def _codegraph_calls(calls: list[list[str]]) -> list[list[str]]:
    """Return the calls that touch the retired unit or reload its manager."""
    return [call for call in calls if CODEGRAPH_UNIT in call or call == RELOAD_CALL]


def test_existing_user_unit_is_stopped_then_removed(tmp_path: Path) -> None:
    """A surviving user unit is stopped, removed with its drop-ins, and reloaded.

    Stopping first matters: removing the file under a running engine would
    leave a process the user manager no longer tracks, still drawing on the
    owner's inotify quota.
    """
    home_dir = tmp_path / "home"
    _install_retired_unit(home_dir)

    calls = _codegraph_calls(_retire(tmp_path / "run", home_dir))

    assert STOP_CALL in calls, f"the retired unit must be stopped; saw {calls!r}"
    assert DISABLE_CALL in calls, (
        f"the retired unit must be disabled so it cannot start again; saw {calls!r}"
    )
    assert calls[-1] == RELOAD_CALL, (
        f"the user manager must reload after the unit is removed; saw {calls!r}"
    )
    assert calls.index(STOP_CALL) < calls.index(RELOAD_CALL), (
        f"the unit must stop before the manager reloads; saw {calls!r}"
    )
    assert not (home_dir / UNIT_PATH).exists(), "the unit file must be removed"
    assert not (home_dir / DROPIN_PATH).parent.exists(), (
        "the drop-in directory must be removed so no stale fragment remains"
    )
    # The fake manager cannot see the files, so the stop-before-removal order is
    # proved from the task file the run just executed.
    names = [
        str(task.get("name"))
        for task in iter_yaml_tasks(load_yaml_tasks(RETIREMENT_TASKS))
    ]
    assert names.index(
        "Stop and disable the retired CodeGraph daemon user unit"
    ) < names.index("Remove the retired CodeGraph daemon user unit"), (
        "the unit must stop while its file still exists"
    )


def test_absent_user_unit_leaves_the_manager_alone(tmp_path: Path) -> None:
    """A host with nothing to retire sees no stop, disable or reload."""
    home_dir = tmp_path / "home"

    calls = _codegraph_calls(_retire(tmp_path / "run", home_dir))

    assert calls == [], f"an absent unit must not touch the manager; saw {calls!r}"


def test_check_mode_reports_but_keeps_the_user_unit(tmp_path: Path) -> None:
    """A dry run must neither stop the unit nor remove its files."""
    home_dir = tmp_path / "home"
    _install_retired_unit(home_dir)

    calls = _codegraph_calls(_retire(tmp_path / "run", home_dir, check_mode=True))

    assert calls == [], f"check mode must not touch the manager; saw {calls!r}"
    assert (home_dir / UNIT_PATH).is_file(), "check mode must keep the unit file"
    assert (home_dir / DROPIN_PATH).is_file(), "check mode must keep the drop-in"


def test_second_converge_is_quiet(tmp_path: Path) -> None:
    """Retirement is idempotent: the second run finds nothing to do."""
    home_dir = tmp_path / "home"
    _install_retired_unit(home_dir)
    _retire(tmp_path / "first", home_dir)

    calls = _codegraph_calls(_retire(tmp_path / "second", home_dir))

    assert calls == [], f"a retired unit must stay retired quietly; saw {calls!r}"
