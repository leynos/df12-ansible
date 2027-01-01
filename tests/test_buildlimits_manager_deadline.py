"""Deadline and restore regressions for the manager refresh.

The readiness query and the restore of drained units are the two places where
the role can wait on systemd. These cases script a stalled query, an expired
deadline and a restore that never starts, and require each to fail within its
bound with the operator diagnostic intact.
"""

from __future__ import annotations

import time
import typing as typ

from buildlimits_manager_refresh_events import (
    failed_message,
    item_failure_message,
    new_events,
)
from buildlimits_manager_refresh_fakes import ManagerState, RefreshFixture
from buildlimits_manager_refresh_harness import harness, prepare

if typ.TYPE_CHECKING:
    from pathlib import Path

INSPECT_TASK = "Inspect each client's user manager"


def test_a_stalled_manager_query_is_bounded(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A stalled systemctl show cannot outlive the client-side bound."""
    state = ManagerState(show_delay=30)
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    role_vars = refresh_fixture.role_vars()
    role_vars["guildmaster_client_manager_timeout"] = 2
    start = len(refresh_fixture.events)
    started = time.monotonic()
    result = manager.converge(role_vars)
    elapsed = time.monotonic() - started
    assert not result.is_successful(), "a stalled query must fail the run"
    assert elapsed < 20, f"the query outlived its bound: {elapsed:.1f}s"
    events = new_events(refresh_fixture.events, start)
    message = item_failure_message(events, INSPECT_TASK) or failed_message(
        events, INSPECT_TASK
    )
    assert "rc=124" in message, message
    assert not [
        argv for argv in refresh_fixture.calls_of("systemctl") if "restart" in argv
    ], "no manager is replaced on an unproven state"


def test_a_failed_restore_is_named_in_the_diagnostic(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A restore that cannot start a unit still reports the operator action."""
    state = ManagerState(
        manager_groups=(4242,),
        restart_groups=(4242,),
        start_fails=True,
    )
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    # The restore retries within the replacement bound, so keep it short.
    role_vars = refresh_fixture.role_vars()
    role_vars["guildmaster_client_manager_timeout"] = 10
    start = len(refresh_fixture.events)
    result = manager.converge(role_vars)
    assert not result.is_successful(), "an unproven replacement must fail"
    events = new_events(refresh_fixture.events, start)
    message = failed_message(events, "Report the failed manager replacement")
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "Units that did not restart" in message, message
    section = message.split("Units that did not restart:", 1)[-1].split(
        "The owner's admission", 1
    )[0]
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "buildlimits-supervisor.service" in section, section
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "buildlimits-sccache.service" in section, section
    restores = {
        argv[-1]
        for argv in refresh_fixture.calls_of("systemctl")
        if "--user" in argv and "start" in argv
    }
    assert restores == {
        "buildlimits-supervisor.service",
        "buildlimits-sccache.service",
    }, restores


def test_a_stalled_restore_is_bounded(
    refresh_fixture: RefreshFixture, tmp_path: Path
) -> None:
    """A stalled restore is killed and still reports the operator action."""
    state = ManagerState(
        manager_groups=(4242,),
        restart_groups=(4242,),
        start_delay=30,
    )
    prepare(refresh_fixture, state)
    manager = harness(refresh_fixture, tmp_path)
    role_vars = refresh_fixture.role_vars()
    role_vars["guildmaster_client_manager_timeout"] = 2
    start = len(refresh_fixture.events)
    started = time.monotonic()
    result = manager.converge(role_vars)
    elapsed = time.monotonic() - started
    assert not result.is_successful(), "an unproven replacement must fail"
    # The two units each retry once with a five-second delay, so the bound is
    # several times the per-call timeout; only an unbounded wait would exceed
    # this generous ceiling.
    assert elapsed < 90, f"the restore outlived its bound: {elapsed:.1f}s"
    events = new_events(refresh_fixture.events, start)
    message = failed_message(events, "Report the failed manager replacement")
    section = message.split("Units that did not restart:", 1)[-1].split(
        "The owner's admission", 1
    )[0]
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "buildlimits-supervisor.service" in section, section
