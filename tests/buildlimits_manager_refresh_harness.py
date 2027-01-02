"""Shared harness for the guildmaster user-manager refresh tests.

The stale, stopped and check-mode cases all run the production client tasks
through real Ansible over the same fixture collection. The harness lives here
so each test module states only the scenario it covers, and so a module can
stay within the linted size ceiling.
"""

from __future__ import annotations

import typing as typ

import pytest
from buildlimits_manager_refresh_events import record_event
from buildlimits_manager_refresh_fakes import (
    ManagerState,
    RefreshFixture,
    create_fixture,
    fake_environment,
    write_manager_proc,
)
from buildlimits_manager_refresh_scripts import (
    install_collection_plugins,
    install_substitutes,
)
from role_harness import RoleHarness, RoleHarnessConfig
from role_harness.runner_streams import run_playbook

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def refresh_fixture(tmp_path: Path) -> RefreshFixture:
    """Create a fixture collection with production plugins and substitutes.

    Parameters
    ----------
    tmp_path
        Disposable root owned by the test.

    Returns
    -------
    RefreshFixture
        The fixture collection, its substitutes and observation files.
    """
    created = create_fixture(tmp_path)
    install_substitutes(created)
    install_collection_plugins(created)
    return created


def harness(fixture: RefreshFixture, tmp_path: Path) -> RoleHarness:
    """Return a harness over the fixture collection's client role.

    Parameters
    ----------
    fixture
        The fixture collection and its substitutes.
    tmp_path
        Disposable root for the harness's private runner state.

    Returns
    -------
    RoleHarness
        A harness that runs the fixture role named `clients`.
    """

    def runner_run(**arguments: object) -> object:
        """Capture ordered events while preserving the real runner result.

        Returns
        -------
        object
            The real Ansible Runner result.
        """
        arguments["event_handler"] = record_event(fixture.events)
        return run_playbook(**arguments)

    return RoleHarness(
        tmp_path / "runner",
        "df12.buildlimits.clients",
        config=RoleHarnessConfig(
            repo_root=fixture.root,
            collections_path=fixture.collections,
            runner_run=typ.cast("typ.Any", runner_run),
            extra_envvars=fake_environment(fixture),
        ),
    )


def prepare(fixture: RefreshFixture, state: ManagerState) -> None:
    """Write the scripted state and the manager's proc entry.

    Parameters
    ----------
    fixture
        The fixture collection and its substitutes.
    state
        The scripted manager and pool state for the run.
    """
    state.write(fixture.state)
    write_manager_proc(fixture, state.manager_pid, state.manager_groups)
    # The replacement manager's process entry must exist before it is asked
    # for, exactly as a real manager's would after systemd starts it.
    replacement = state.as_replacement()
    write_manager_proc(fixture, replacement.manager_pid, replacement.manager_groups)
    fixture.calls.write_text("", encoding="utf-8")
    fixture.events.clear()


def report_message(fixture: RefreshFixture) -> str:
    """Return the check-mode replacement message the role reported.

    Returns
    -------
    str
        The rendered report's standard output, or an empty string.
    """
    for event in fixture.events:
        if event.get("event") not in {"runner_on_ok", "runner_on_failed"}:
            continue
        data = typ.cast("dict[str, object]", event.get("event_data", {}))
        if data.get("task") != "Report the manager replacement in check mode":
            continue
        result = typ.cast("dict[str, object]", data.get("res", {}))
        message = result.get("stdout", "")
        if isinstance(message, str):
            return message
    return ""
