"""Failure and check-mode behaviour of the archive-timer retirement.

These cases pin the closed failure of an unreadable or still-enabled timer
state, the unavailability of the owner's manager, and the truthful check-mode
report, which must not require a manager.
"""

from __future__ import annotations

import collections.abc as cabc
import typing as typ
from pathlib import Path

import pytest
from admission_archive_timer_fixtures import (
    SERVICE,
    TIMER,
    Retirement,
    _calls,
    _failed_tasks,
    _harness,
    _retire,
    _retire_check,
    _task_messages,
)

if typ.TYPE_CHECKING:
    from role_harness import RoleResult


def _run(
    tmp_path: Path,
    scenario: cabc.Mapping[str, object],
    case: Retirement | None = None,
    *,
    check: bool = False,
) -> tuple[RoleResult, list[list[str]]]:
    """Run one retirement scenario and return its result and call log.

    Returns
    -------
    tuple[RoleResult, list[list[str]]]
        The harness result and the recorded systemctl calls.
    """
    harness, calls = _harness(tmp_path, scenario)
    runner = _retire_check if check else _retire
    result = runner(harness, tmp_path / "home", case or Retirement())
    return result, _calls(calls)


def _unit_mutations(calls: list[list[str]]) -> list[list[str]]:
    """Return calls that stop, disable, start, restart or enable either unit."""
    verbs = {"stop", "disable", "start", "restart", "enable"}
    return [
        call
        for call in calls
        if (TIMER in call or SERVICE in call) and verbs & set(call)
    ]


def test_an_unreadable_timer_state_fails_and_names_the_timer(tmp_path: Path) -> None:
    """An unexpected is-enabled answer must stop the run, not pass as disabled."""
    result, _calls_file = _run(
        tmp_path,
        {
            "enabled": "unknown",
            "enabled_rc": 2,
            "enabled_rc_sequence": [2],
            "active": "inactive",
            "active_rc": 3,
            "service_active": "inactive",
        },
    )

    assert not result.is_successful(), result
    assert "Require a readable outcome archive timer state" in _failed_tasks(
        tmp_path
    ), "the unreadable-state guard must be the failed task"


@pytest.mark.parametrize(
    ("reenabled", "reenabled_rc"),
    [("unknown", 2), ("enabled", 0)],
    ids=("unreadable", "still-enabled"),
)
def test_a_bad_enablement_re_read_fails_closed(
    tmp_path: Path, reenabled: str, reenabled_rc: int
) -> None:
    """An unreadable or still-enabled re-read must not pass as retirement."""
    result, _calls_file = _run(
        tmp_path,
        {
            "enabled": "enabled",
            "enabled_rc": 0,
            "enabled_sequence": ["enabled", reenabled],
            "enabled_rc_sequence": [0, reenabled_rc],
            "active": "active",
            "active_rc": 0,
            "service_active": "inactive",
        },
    )

    assert not result.is_successful(), result
    assert "Require a readable outcome archive timer enablement" in _failed_tasks(
        tmp_path
    ), "the bad re-read must stop the run"


def test_a_converged_disabled_timer_reports_no_change(tmp_path: Path) -> None:
    """A retired timer whose state is already disabled is an idempotent no-op."""
    result, calls = _run(
        tmp_path,
        {
            "enabled": "disabled",
            "enabled_rc": 1,
            "active": "inactive",
            "active_rc": 3,
            "service_active": "inactive",
        },
    )

    assert result.is_successful(), result
    assert result.changed_count == 0, result
    assert [
        "--user",
        "stop",
        "buildlimits-outcome-archive.service",
    ] in calls, "the service barrier must still run for a converged timer"
    mutations = [
        call for call in _unit_mutations(calls) if call != ["--user", "stop", SERVICE]
    ]
    assert not mutations, (
        "a converged disabled timer must not be stopped or disabled again"
    )


@pytest.mark.parametrize(
    "manager", ["running", "offline"], ids=("manager-up", "manager-down")
)
def test_check_mode_reports_the_planned_retirement_without_mutation(
    tmp_path: Path, manager: str
) -> None:
    """Check mode states the planned change without a manager or a mutation."""
    result, calls = _run(
        tmp_path,
        {
            "manager": manager,
            "enabled": "enabled",
            "enabled_rc": 0,
            "active": "active",
            "active_rc": 0,
            "service_active": "inactive",
        },
        check=True,
    )

    assert result.is_successful(), result
    assert result.changed_count >= 1, "the planned retirement must report a change"
    assert not _unit_mutations(calls), "check mode must not mutate the timer"


def test_check_mode_reports_unknown_live_state_without_a_link(
    tmp_path: Path,
) -> None:
    """A manually started timer leaves the live state unknown in check mode."""
    result, calls = _run(
        tmp_path,
        {
            "enabled": "disabled",
            "enabled_rc": 1,
            "active": "inactive",
            "active_rc": 3,
            "service_active": "inactive",
        },
        Retirement(enablement_link=False),
        check=True,
    )

    assert result.is_successful(), result
    messages = _task_messages(
        tmp_path, "Report the planned outcome archive timer retirement in check mode"
    )
    assert any("unknown" in message for message in messages), (
        "check mode must report the live state as unknown, not as no change"
    )
    assert not _unit_mutations(calls), "check mode must not mutate the timer"


@pytest.mark.parametrize("link", [True, False], ids=("link-present", "link-absent"))
def test_an_unavailable_manager_fails_closed(tmp_path: Path, link: bool) -> None:
    """An unresponsive manager may hold a live unit, with or without a link."""
    socket = tmp_path / "systemd-private"
    socket.write_text("", encoding="utf-8")
    result, _calls_file = _run(
        tmp_path,
        {
            "manager": "offline",
            "enabled": "enabled",
            "enabled_rc": 0,
            "active": "active",
            "active_rc": 0,
            "service_active": "active",
        },
        Retirement(enablement_link=link, manager_socket=str(socket)),
    )

    assert not result.is_successful(), result
    assert "Require the owner's user manager before retiring the timer" in (
        _failed_tasks(tmp_path)
    ), "an unavailable manager must fail closed before the policy change"


def test_a_disable_followed_by_a_second_converge_is_idempotent(
    tmp_path: Path,
) -> None:
    """A stateful disable leaves the second run with nothing to mutate."""
    scenario = {
        "stateful": True,
        "enabled": "enabled",
        "enabled_rc": 0,
        "active": "active",
        "active_rc": 0,
        "service_active": "inactive",
    }
    first, calls = _run(tmp_path, scenario)
    assert first.is_successful(), first
    assert any("disable" in call and TIMER in call for call in calls), (
        "the first run must disable the timer"
    )
    assert any("stop" in call and TIMER in call for call in calls), (
        "the first run must stop the timer"
    )
    (tmp_path / "home/restart-notified").unlink(missing_ok=True)
    before = len(calls)

    second, calls = _run(tmp_path, scenario, Retirement(enablement_link=False))

    assert second.is_successful(), second
    assert second.changed_count == 0, second
    mutations = [
        call
        for call in _unit_mutations(calls[before:])
        if call != ["--user", "stop", SERVICE]
    ]
    assert not mutations, "a converged retirement must not mutate a unit again"


@pytest.mark.parametrize(
    ("manager", "manager_rc", "process_rc"),
    [("", 124, 1), ("offline", 1, 0)],
    ids=("rc-124-timeout", "live-process"),
)
def test_an_indeterminate_manager_fails_closed(
    tmp_path: Path, manager: str, manager_rc: int, process_rc: int
) -> None:
    """A timeout or a live manager process must fail closed without evidence."""
    result, _calls_file = _run(
        tmp_path,
        {
            "manager": manager,
            "manager_rc": manager_rc,
            "manager_process_rc": process_rc,
            "enabled": "disabled",
            "enabled_rc": 1,
            "active": "inactive",
            "active_rc": 3,
            "service_active": "inactive",
        },
        Retirement(
            enablement_link=False,
            manager_socket=str(tmp_path / "no-such-systemd-private"),
        ),
    )

    assert not result.is_successful(), result
    assert "Require the owner's user manager before retiring the timer" in (
        _failed_tasks(tmp_path)
    ), "an indeterminate manager must fail closed"


def test_a_confirmed_absent_manager_with_no_link_is_a_no_op(
    tmp_path: Path,
) -> None:
    """A fresh deferred host has no socket, link or process, so nothing lives."""
    result, calls = _run(
        tmp_path,
        {
            "manager": "offline",
            "manager_rc": 1,
            "manager_process_rc": 1,
            "enabled": "disabled",
            "enabled_rc": 1,
            "active": "inactive",
            "active_rc": 3,
            "service_active": "inactive",
        },
        Retirement(
            enablement_link=False,
            manager_socket=str(tmp_path / "no-such-systemd-private"),
        ),
    )

    assert result.is_successful(), result
    assert result.changed_count == 0, result
    assert not _unit_mutations(calls), "no unit can be live, so nothing mutates"
