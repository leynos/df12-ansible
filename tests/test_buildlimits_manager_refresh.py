"""Regressions for refreshing a stale systemd user manager's groups.

A first provisioning run adds the owner to the device group, but a user manager
that was already running keeps the credentials it started with. Every user
service it starts, including the admission supervisor, then lacks the group and
cannot open the token device. Restarting the user manager is the only way to
give the manager, and the services it starts, the new membership. Restarting it
on every run would interrupt managed compilation work, so provisioning must
decide from the running manager's credentials alone.

These tests run the production client-authorisation tasks through real Ansible.
The credential queries read a fixture proc tree and the production
`user_manager_info` module; the system manager is a substitute that records
every mutating call.
"""

from __future__ import annotations

import typing as typ

import pytest
from buildlimits_manager_refresh_events import (
    failed_message,
    item_failure_message,
    new_events,
    task_names,
)
from buildlimits_manager_refresh_fakes import (
    CLIENT_UNIT,
    ManagerState,
    RefreshFixture,
    write_manager_proc,
)
from buildlimits_manager_refresh_harness import harness, prepare
from guildmaster_runner_events import run_report

if typ.TYPE_CHECKING:
    from pathlib import Path

REFRESH_TASK = "Replace a user manager that lacks the device group"
READ_POOL_TASK = "Read the pool before replacing a manager"
WAIT_TASK = "Wait until nothing holds the token device"
REPLACE_TASK = "Replace the user manager that lacks the device group"
STOP_TASK = "Stop the running user units, which drains their work"
START_TASK = "Start the units that were running again"
INSPECT_TASK = "Inspect each client's user manager"
READY_TASK = "Wait for the replacement manager to hold the device group"


def test_a_stale_manager_is_restarted_once_after_draining(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """The GTID case: membership is current but the manager predates it."""
    state = ManagerState(manager_groups=(4242,))
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    start = len(refresh_fixture.events)
    result = manager.converge(refresh_fixture.role_vars())
    assert result.is_successful(), run_report(
        result, new_events(refresh_fixture.events, start)
    )
    restarts = [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ]
    assert len(restarts) == 1, restarts
    assert restarts[0][-1] == CLIENT_UNIT, restarts
    operations = refresh_fixture.operations()
    restart_index = next(
        index for index, (_, argv) in enumerate(operations) if "restart" in argv
    )
    stopped = {
        argv[-1]
        for index, (_, argv) in enumerate(operations)
        if "stop" in argv and index < restart_index
    }
    assert stopped == {
        "buildlimits-sccache.service",
        "buildlimits-supervisor.service",
    }, "every configured unit stops before the manager is replaced"
    starts = [argv for _, argv in operations if "start" in argv]
    assert [argv[-1] for argv in starts] == [
        "buildlimits-supervisor.service",
        "buildlimits-sccache.service",
    ], "admission is restored before its cache"
    assert refresh_fixture.pool_scans() >= 1, "the drain waits for an empty holder scan"


def test_an_activating_manager_without_the_group_is_restarted(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A manager still starting is inspected through its live main process."""
    state = ManagerState(manager_groups=(4242,), active_state="activating")
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    start = len(refresh_fixture.events)
    result = manager.converge(refresh_fixture.role_vars())
    assert result.is_successful(), run_report(
        result, new_events(refresh_fixture.events, start)
    )
    restarts = [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ]
    assert len(restarts) == 1, restarts


def test_a_manager_that_already_holds_the_group_is_left_running(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A second unchanged convergence must not restart the manager."""
    state = ManagerState(manager_groups=(990, 4242))
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    start = len(refresh_fixture.events)
    result = manager.converge(refresh_fixture.role_vars())
    assert result.is_successful(), run_report(
        result, new_events(refresh_fixture.events, start)
    )
    assert not [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ], "an unchanged manager is never restarted"
    assert not refresh_fixture.operations(), "nothing is stopped or started"
    assert INSPECT_TASK in task_names(new_events(refresh_fixture.events, 0)), (
        "an explicit query is the only way to know the manager is current"
    )
    assert not refresh_fixture.pool_scans(), "the pool is not drained for no reason"


def test_a_primary_group_member_is_not_stale(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A manager whose filesystem group is the device group is current."""
    state = ManagerState(
        manager_groups=(),
    )
    prepare(refresh_fixture, state)
    status = refresh_fixture.proc_root / str(state.manager_pid) / "status"
    status.write_text(
        "Name:\tsystemd\nGid:\t990\t990\t990\t990\nGroups:\t \n",
        encoding="utf-8",
    )
    manager = harness(refresh_fixture, tmp_path)
    start = len(refresh_fixture.events)
    result = manager.converge(refresh_fixture.role_vars())
    assert result.is_successful(), run_report(
        result, new_events(refresh_fixture.events, start)
    )
    assert not [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ], "a manager whose filesystem group is the device group is current"


def test_a_failed_restart_reports_bounded_diagnostics(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A failed replacement names the manager, the group and the next action."""
    state = ManagerState(manager_groups=(4242,), restart_fails=True)
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    start = len(refresh_fixture.events)
    result = manager.converge(refresh_fixture.role_vars())
    assert not result.is_successful(), result
    events = new_events(refresh_fixture.events, start)
    message = failed_message(events, "Report the failed manager replacement")
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "user@4242.service" in message, message
    assert "guild" in message, message
    assert "Operator action" in message, message
    assert "manager start failed" in message, message
    assert "Previous manager process: 812" in message, message
    assert "account identity" not in message.lower(), "diagnostics are bounded"


def test_the_holder_barrier_blocks_a_restart(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A complete but non-empty scan must stop before the manager is replaced."""
    state = ManagerState(manager_groups=(4242,), holders=(4242,))
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    # The holder never leaves, so the drain runs to its deadline.
    role_vars = refresh_fixture.role_vars()
    role_vars["guildmaster_drain_timeout"] = 10
    start = len(refresh_fixture.events)
    result = manager.converge(role_vars)
    assert not result.is_successful(), "a held device must stop the run"
    assert not [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ], "no manager is replaced while the device has a holder"
    events = new_events(refresh_fixture.events, start)
    names = task_names(events)
    assert READ_POOL_TASK in names, names


def test_a_manager_that_exits_during_the_drain_is_started_not_restarted(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A manager that vanishes mid-drain is absent, not stale."""
    state = ManagerState(manager_groups=(4242,), vanish_during_drain=True)
    prepare(refresh_fixture, state)
    (refresh_fixture.linger_root / "builder").touch()
    # The start after a vanished manager gives it the first free identifier.
    write_manager_proc(refresh_fixture, 1, state.restart_groups)
    manager = harness(refresh_fixture, tmp_path)
    start = len(refresh_fixture.events)
    result = manager.converge(refresh_fixture.role_vars())
    assert result.is_successful(), run_report(
        result, new_events(refresh_fixture.events, start)
    )
    calls = refresh_fixture.calls_of("systemctl")
    manager_starts = [
        argv
        for argv in calls
        if "start" in argv and "restart" not in argv and CLIENT_UNIT in argv
    ]
    assert len(manager_starts) == 1, manager_starts
    assert not [argv for argv in calls if "restart" in argv], (
        "a manager that is not running is never restarted"
    )
    restored = [argv for _, argv in refresh_fixture.operations() if "start" in argv]
    assert {argv[-1] for argv in restored} >= {
        "buildlimits-supervisor.service",
        "buildlimits-sccache.service",
    }, "the drained units come back"


def test_a_replacement_that_still_lacks_the_group_fails(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A new process without the group is not a recovery, and nothing restores."""
    state = ManagerState(manager_groups=(4242,), restart_groups=(4242,))
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    # The readiness proof runs to its deadline, so keep that bound short.
    role_vars = refresh_fixture.role_vars()
    role_vars["guildmaster_client_manager_timeout"] = 10
    result = manager.converge(role_vars)
    assert not result.is_successful(), "a replacement without the group must fail"
    restarts = [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ]
    assert len(restarts) == 1, restarts
    operations = refresh_fixture.operations()
    restart_index = next(
        index for index, (_, argv) in enumerate(operations) if "restart" in argv
    )
    start_indexes = [
        index for index, (_, argv) in enumerate(operations) if "start" in argv
    ]
    restored = [operations[index][1][-1] for index in start_indexes]
    assert restored == [
        "buildlimits-supervisor.service",
        "buildlimits-sccache.service",
    ], "the failure restores every stopped unit, admission before its cache"
    assert all(index > restart_index for index in start_indexes), (
        "restoration follows the failed readiness proof, never precedes it"
    )


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        pytest.param(
            ManagerState(unreadable_unit_state=True),
            "an unknown state must fail closed",
            id="unreadable-unit-state",
        ),
        pytest.param(
            ManagerState(holders_complete=False),
            "an unread holder must stop the run",
            id="incomplete-holder-scan",
        ),
        pytest.param(
            ManagerState(is_active_answer="unknown"),
            "an unrecognised state must fail closed",
            id="unrecognised-unit-state",
        ),
    ],
)
def test_an_unknown_drain_state_blocks_the_restart(
    refresh_fixture: RefreshFixture,
    tmp_path: Path,
    state: ManagerState,
    reason: str,
) -> None:
    """A drain that cannot be proven blocks every restart."""
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    # The unproven drain runs to its deadline rather than waiting on holders.
    role_vars = refresh_fixture.role_vars()
    role_vars["guildmaster_drain_timeout"] = 10
    result = manager.converge(role_vars)
    assert not result.is_successful(), reason
    assert not [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ], "no manager is replaced while the drain is unproven"


def test_an_absent_client_account_fails_before_any_restart(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A missing account is an actionable failure, not a stale manager."""
    state = ManagerState(manager_groups=(4242,), account_exists=False)
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    start = len(refresh_fixture.events)
    result = manager.converge(refresh_fixture.role_vars())
    assert not result.is_successful(), result
    events = new_events(refresh_fixture.events, start)
    item_message = item_failure_message(
        events, "Require a client account and its device group"
    )
    assert "builder" in item_message, item_message
    assert "does not exist" in item_message, item_message
    assert not refresh_fixture.operations(), "nothing is stopped or started"
    assert INSPECT_TASK in task_names(new_events(refresh_fixture.events, 0)), (
        "an explicit query is the only way to know the manager is current"
    )


def test_a_stopped_lingering_manager_is_started(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A stopped manager with linger is started rather than restarted."""
    state = ManagerState(manager_pid=0, manager_groups=())
    prepare(refresh_fixture, state)
    (refresh_fixture.linger_root / "builder").touch()
    manager = harness(refresh_fixture, tmp_path)
    start = len(refresh_fixture.events)
    result = manager.converge(refresh_fixture.role_vars())
    assert result.is_successful(), run_report(
        result, new_events(refresh_fixture.events, start)
    )
    starts = [
        argv
        for argv in refresh_fixture.calls_of("systemctl")
        if "start" in argv and argv[-1] == CLIENT_UNIT
    ]
    assert len(starts) == 1, starts
    assert not [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ], "a stopped manager is started, not restarted"


def test_a_stopped_manager_without_linger_is_left_alone(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A manager logind will not keep running is not started."""
    state = ManagerState(manager_pid=0, manager_groups=())
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    start = len(refresh_fixture.events)
    result = manager.converge(refresh_fixture.role_vars())
    assert result.is_successful(), run_report(
        result, new_events(refresh_fixture.events, start)
    )
    assert not [
        argv
        for argv in refresh_fixture.calls_of("systemctl")
        if argv[-1] == CLIENT_UNIT and ("start" in argv or "restart" in argv)
    ], "linger decides whether a stopped manager is started"
