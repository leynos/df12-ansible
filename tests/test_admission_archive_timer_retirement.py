"""Exercise the archive-timer retirement through real Ansible.

The timer is retired when archiving is disabled, and also when a changed policy
has not yet been adopted by the running supervisor, because the archive command
reads ``supervisor.toml`` directly. The decision runs before the policy write
and independently of ``admission_activate``.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
import yaml
from admission_archive_timer_fixtures import (
    MAIN_TASKS,
    SERVICE,
    TIMER,
    Retirement,
    _calls,
    _harness,
    _retire,
)


class _EnabledTimerCase(typ.NamedTuple):
    """One enablement shape and whether its runtime link must go."""

    enabled: str
    reenabled: str
    runtime_disable: bool


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _EnabledTimerCase("enabled", "disabled", False), id="persistent-only"
        ),
        pytest.param(
            _EnabledTimerCase("enabled-runtime", "enabled-runtime", True),
            id="runtime-only",
        ),
        pytest.param(
            _EnabledTimerCase("enabled", "enabled-runtime", True),
            id="both-forms",
        ),
    ],
)
def test_an_enabled_timer_is_stopped_and_disabled(
    tmp_path: Path, case: _EnabledTimerCase
) -> None:
    """A previously enabled and active timer is retired before the policy."""
    harness, calls = _harness(
        tmp_path,
        {
            "enabled": case.enabled,
            "enabled_rc": 0,
            "enabled_sequence": [case.enabled, case.reenabled],
            "active": "active",
            "active_rc": 0,
            "service_active": "active",
        },
    )

    result = _retire(harness, tmp_path / "home", Retirement())

    assert result.is_successful(), result
    arguments = _calls(calls)
    assert any("stop" in call and TIMER in call for call in arguments), (
        "an active timer must be stopped"
    )
    assert any("disable" in call and TIMER in call for call in arguments), (
        "an enabled timer must be disabled"
    )
    assert (
        ["--user", "disable", "--runtime", TIMER] in arguments
    ) == case.runtime_disable, (
        "a runtime enablement must be removed and a persistent one must not"
    )
    assert ["--user", "stop", SERVICE] in arguments, (
        "a running archive command must be stopped before the policy changes"
    )
    timer_stop = next(
        index
        for index, call in enumerate(arguments)
        if "stop" in call and TIMER in call
    )
    service_stop = arguments.index(["--user", "stop", SERVICE])
    assert timer_stop < service_stop, (
        "the timer must stop before the service so a new firing cannot start"
    )


def test_a_disabled_timer_is_left_alone(tmp_path: Path) -> None:
    """A live manager is asked, and an inactive timer needs no mutation."""
    harness, calls = _harness(
        tmp_path,
        {
            "enabled": "disabled",
            "enabled_rc": 1,
            "active": "inactive",
            "active_rc": 3,
            "service_active": "inactive",
        },
    )

    result = _retire(harness, tmp_path / "home", Retirement(enablement_link=False))

    assert result.is_successful(), result
    assert result.changed_count == 0, result
    assert not any(
        TIMER in call and {"stop", "disable", "start", "enable"} & set(call)
        for call in _calls(calls)
    ), "an inactive timer must not be stopped or disabled"


def test_an_active_timer_without_an_enablement_link_is_still_stopped(
    tmp_path: Path,
) -> None:
    """A manually started timer can be live with no enablement link."""
    harness, calls = _harness(
        tmp_path,
        {
            "enabled": "disabled",
            "enabled_rc": 1,
            "active": "active",
            "active_rc": 0,
            "service_active": "inactive",
        },
    )

    result = _retire(
        harness,
        tmp_path / "home",
        Retirement(archive_enabled=True, config_changed=True, enablement_link=False),
    )

    assert result.is_successful(), result
    assert any("stop" in call and TIMER in call for call in _calls(calls)), (
        "a live timer must be stopped even without an enablement link"
    )


def test_an_activating_timer_is_stopped_even_when_both_queries_fail(
    tmp_path: Path,
) -> None:
    """A transient start is non-quiescent even when the exit statuses say no."""
    harness, calls = _harness(
        tmp_path,
        {
            "enabled": "disabled",
            "enabled_rc": 1,
            "active": "activating",
            "active_rc": 3,
            "service_active": "inactive",
        },
    )

    result = _retire(harness, tmp_path / "home", Retirement())

    assert result.is_successful(), result
    assert any("stop" in call and TIMER in call for call in _calls(calls)), (
        "an activating timer must be stopped before the policy changes"
    )


@pytest.mark.parametrize(
    ("archive_enabled", "config_changed", "retires"),
    [
        (True, False, False),
        (True, True, True),
        (False, False, True),
        (False, True, True),
    ],
    ids=(
        "enabled-unchanged",
        "enabled-changed-policy",
        "disabled-unchanged",
        "disabled-changed-policy",
    ),
)
def test_the_decision_to_retire_follows_the_switch_and_the_policy(
    tmp_path: Path, archive_enabled: bool, config_changed: bool, retires: bool
) -> None:
    """The timer is retired for a disabled switch or a changed policy."""
    harness, calls = _harness(
        tmp_path,
        {
            "enabled": "enabled",
            "enabled_rc": 0,
            "enabled_sequence": ["enabled", "disabled"],
            "enabled_rc_sequence": [0, 1],
            "active": "inactive",
            "active_rc": 3,
            "service_active": "inactive",
        },
    )

    result = _retire(
        harness,
        tmp_path / "home",
        Retirement(archive_enabled=archive_enabled, config_changed=config_changed),
    )

    assert result.is_successful(), result
    stopped = any("stop" in call and TIMER in call for call in _calls(calls))
    assert stopped == retires, "an unchanged enabled policy must keep the timer running"


def test_the_retirement_runs_before_the_policy_and_without_activation() -> None:
    """The task file decides after the preflight and before the policy write."""
    tasks = typ.cast(
        "list[dict[str, object]]",
        yaml.safe_load(MAIN_TASKS.read_text(encoding="utf-8")),
    )
    names = [typ.cast("str", task.get("name", "")) for task in tasks]
    retirement = next(
        index
        for index, name in enumerate(names)
        if name == "Retire the outcome archive timer before a changed policy"
    )
    preflight = next(
        index
        for index, name in enumerate(names)
        if name == "Check whether the supervisor inputs would change"
    )
    units = next(
        index
        for index, name in enumerate(names)
        if name == "Configure the supervisor and its user units"
    )
    include = tasks[retirement]
    assert include["ansible.builtin.include_tasks"] == "archive_timer.yml", (
        "the retirement must run the production archive-timer tasks"
    )
    assert preflight < retirement < units, (
        "the preflight and retirement must precede the policy write"
    )
    assert "when" not in include, (
        "the task file must decide from the preflight and the switch"
    )
