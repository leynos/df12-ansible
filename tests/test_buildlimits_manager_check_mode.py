"""Check-mode predictions for the guildmaster user-manager refresh.

A dry run cannot change the account, so the grant that a real run makes first
is only simulated. These cases pin what the role reports from that simulated
state: the restart a first grant would cause, nothing for a manager that is
already current, and a start for a stopped lingering manager.
"""

from __future__ import annotations

import typing as typ

from buildlimits_manager_refresh_events import explain_failure
from buildlimits_manager_refresh_fakes import ManagerState, RefreshFixture
from buildlimits_manager_refresh_harness import (
    harness,
    prepare,
    report_message,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


def test_check_mode_reports_the_restart_a_first_grant_would_need(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A dry run reports the restart a simulated first grant would make."""
    # The account has not been granted the group yet (check mode simulates
    # that), and the running manager started before the grant, so the real run
    # would make it stale and restart it.
    state = ManagerState(manager_groups=(4242,), account_groups=(4242,))
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    result = manager.check(refresh_fixture.role_vars())
    assert result.is_successful(), explain_failure(result, refresh_fixture.events)
    assert result.changed_count > 0, "the planned restart is reported"
    message = report_message(refresh_fixture)
    assert "restarted" in message, message
    assert "does not hold guild" in message, "the report names the missing credential"
    assert not [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ], "check mode changes nothing"


def test_check_mode_leaves_a_manager_that_already_holds_the_group_alone(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A first grant reports nothing for a manager that already has the group."""
    # The account is not a member yet, but the manager was started after an
    # earlier grant, so the real run would find it current and leave it alone.
    state = ManagerState(manager_groups=(990, 4242), account_groups=(4242,))
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    result = manager.check(refresh_fixture.role_vars())
    assert result.is_successful(), explain_failure(result, refresh_fixture.events)
    assert not report_message(refresh_fixture), "a current manager is not reported"
    assert result.changed_count == 0, "check mode predicts no change"


def test_check_mode_reports_a_start_for_a_first_grant_and_stopped_manager(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A first grant that finds a stopped manager reports a start."""
    state = ManagerState(manager_pid=0, account_groups=(4242,))
    prepare(refresh_fixture, state)
    (refresh_fixture.linger_root / "builder").touch()
    manager = harness(refresh_fixture, tmp_path)
    result = manager.check(refresh_fixture.role_vars())
    assert result.is_successful(), explain_failure(result, refresh_fixture.events)
    message = report_message(refresh_fixture)
    assert "started" in message, message
    assert "restarted" not in message, message
    assert "its manager is not running" in message, message
