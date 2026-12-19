"""Restart-reason attribution and lifecycle counting from journal entries.

systemd's PID 1 job records say that the engine started, stopped or failed;
CodeGraph records say why. These tests drive :func:`apply_entry` with the real
emitter's output and with systemd-shaped entries, and pin the attribution
rules, the trust boundary and the monotonic-counter invariants.

Run with::

    make test
"""

from __future__ import annotations

import pytest
from codegraph_telemetry_support import (
    ENGINE_UNIT,
    FAILURE_RESULT,
    LIVENESS_UNIT,
    RESTART_SCHEDULED,
    STARTED,
    STOPPED,
    Dynamic,
    liveness_entry,
    systemd_entry,
    telemetry_entry,
    telemetry_module,
)
from hypothesis import given
from hypothesis import strategies as st

lifecycle = telemetry_module("codegraph_sampler", "lifecycle")
state = telemetry_module("codegraph_sampler", "state")

TRUST = lifecycle.Trust(ENGINE_UNIT, LIVENESS_UNIT)
LIVENESS_RESTART = {"restart_reason": "liveness_check", "restart_action": "restart"}
PROVISIONING_RESTART = {"restart_reason": "provisioning", "restart_action": "restart"}


def _apply(*entries: dict[str, object]) -> tuple[Dynamic, list[str | None]]:
    """Apply entries in order to a fresh state.

    Returns
    -------
    tuple[Dynamic, list[str | None]]
        The state and each entry's rejection.
    """
    current = state.State()
    return current, [lifecycle.apply_entry(current, entry, TRUST) for entry in entries]


def _restarts(current: Dynamic) -> dict[str, int]:
    """Return the non-zero restart counters."""
    return {
        reason: current.value("restarts", reason)
        for reason in lifecycle.RESTART_REASONS
        if current.value("restarts", reason)
    }


def test_a_liveness_announcement_attributes_the_next_start() -> None:
    """The announced cause, not the start itself, names the reason."""
    current, rejected = _apply(
        liveness_entry("engine_restart", 100.0, **LIVENESS_RESTART),
        systemd_entry(STOPPED, 101.0),
        systemd_entry(STARTED, 102.0),
    )

    assert rejected == [None, None, None], "every entry is trusted and valid"
    assert _restarts(current) == {"liveness_check": 1}, "the start is liveness's"
    assert current.value("starts") == 1, "the start is also counted on its own"
    assert current.pending is None, "the cause is consumed by the start"


def test_a_provisioning_announcement_attributes_the_next_start() -> None:
    """Role-driven restarts are told apart from the liveness check's."""
    current, _ = _apply(
        telemetry_entry("provisioning", "engine_restart", 10.0, **PROVISIONING_RESTART),
        systemd_entry(STARTED, 12.0),
    )
    assert _restarts(current) == {"provisioning": 1}, "the role caused this start"


def test_a_scheduled_restart_is_automatic() -> None:
    """Systemd's own restart schedule marks a crash or idle-exit restart."""
    current, _ = _apply(
        systemd_entry(RESTART_SCHEDULED, 50.0),
        systemd_entry(STOPPED, 50.1),
        systemd_entry(STARTED, 55.0),
    )
    assert _restarts(current) == {"automatic": 1}, "the schedule is the cause"
    assert current.value("transitions", "restart_scheduled") == 1, (
        "the scheduling is itself a counted transition"
    )


def test_a_start_without_a_recent_cause_is_other() -> None:
    """Boot and operator starts have no announcement and count as other."""
    current, _ = _apply(systemd_entry(STARTED, 1000.0))
    assert _restarts(current) == {"other": 1}, "an unexplained start is other"


def test_a_stale_cause_is_not_attributed() -> None:
    """A cause whose restart never happened must not claim a later start."""
    current, _ = _apply(
        liveness_entry("engine_restart", 100.0, **LIVENESS_RESTART),
        systemd_entry(STARTED, 100.0 + lifecycle.CAUSE_WINDOW_SECONDS + 1),
    )
    assert _restarts(current) == {"other": 1}, "the old announcement has expired"


def test_each_cause_is_used_once() -> None:
    """Two starts after one announcement attribute only the first."""
    current, _ = _apply(
        liveness_entry("engine_restart", 100.0, **LIVENESS_RESTART),
        systemd_entry(STARTED, 101.0),
        systemd_entry(STARTED, 102.0),
    )
    assert _restarts(current) == {"liveness_check": 1, "other": 1}, (
        "expected _restarts(current) == {'liveness_check': 1, 'other': 1}"
    )


def test_a_failure_is_counted_by_its_bounded_result() -> None:
    """The failure result is mapped to the fixed vocabulary."""
    current, _ = _apply(
        systemd_entry(FAILURE_RESULT, 1.0, UNIT_RESULT="oom-kill"),
        systemd_entry(FAILURE_RESULT, 2.0, UNIT_RESULT="start-limit-hit"),
        systemd_entry(FAILURE_RESULT, 3.0, UNIT_RESULT="/etc/passwd"),
        systemd_entry(FAILURE_RESULT, 4.0),
    )
    counted = {r: current.value("failures", r) for r in lifecycle.FAILURE_RESULTS}
    assert {r: n for r, n in counted.items() if n} == {
        "oom_kill": 1,
        "start_limit_hit": 1,
        "other": 2,
    }, "an unknown or missing result is other, never the raw text"
    assert current.value("transitions", "failed") == 4, (
        "expected current.value('transitions', 'failed') == 4"
    )


def test_probe_records_become_outcome_failure_and_skip_counters() -> None:
    """Each probe record moves exactly the counters its fields name."""
    current, _ = _apply(
        liveness_entry(
            "engine_probe", 10.0, outcome="healthy", history="ok", attempt=1
        ),
        liveness_entry(
            "engine_probe",
            20.0,
            outcome="restarted",
            probe_failure="initialize_timeout",
            history="ok",
            attempts=3,
        ),
        liveness_entry(
            "engine_probe",
            30.0,
            outcome="skipped",
            skip_reason="startup_grace",
            history="ok",
        ),
    )
    assert current.value("probe_runs", "healthy") == 1, (
        "expected current.value('probe_runs', 'healthy') == 1"
    )
    assert current.value("probe_runs", "restarted") == 1, (
        "expected current.value('probe_runs', 'restarted') == 1"
    )
    assert current.value("probe_runs", "skipped") == 1, (
        "expected current.value('probe_runs', 'skipped') == 1"
    )
    assert current.value("probe_failures", "initialize_timeout") == 1, (
        "expected current.value('probe_failures', 'initialize_timeout') == 1"
    )
    assert current.value("probe_skips", "startup_grace") == 1, (
        "expected current.value('probe_skips', 'startup_grace') == 1"
    )
    assert current.stamps == {"last_probe_run": 30.0, "last_healthy": 10.0}, (
        "the stamps hold journal times, not the sampler's clock"
    )


@pytest.mark.parametrize(
    "entry",
    [
        liveness_entry("engine_probe", 1.0, outcome="healthy", history="ok")
        | {"_UID": "1000"},
        liveness_entry("engine_probe", 1.0, outcome="healthy", history="ok")
        | {"_SYSTEMD_UNIT": "evil.service"},
        {
            key: value
            for key, value in liveness_entry(
                "engine_probe", 1.0, outcome="healthy", history="ok"
            ).items()
            if key != "_SYSTEMD_UNIT"
        },
        telemetry_entry(
            "provisioning", "engine_restart", 1.0, _uid="1000", **PROVISIONING_RESTART
        ),
        systemd_entry(STARTED, 1.0, _PID="4242"),
        systemd_entry(STARTED, 1.0, UNIT="other.service"),
    ],
    ids=[
        "owner-uid",
        "wrong-unit",
        "no-unit",
        "owner-provisioning",
        "not-pid-1",
        "other-unit",
    ],
)
def test_a_record_journald_does_not_attest_is_untrusted(
    entry: dict[str, object],
) -> None:
    """Self-reported claims never move a counter."""
    current, rejected = _apply(entry)
    assert rejected == [lifecycle.REJECTED_UNTRUSTED], "the entry is refused"
    assert current.counters == {}, "no counter may move"
    assert current.pending is None, "no cause may be recorded"


@pytest.mark.parametrize(
    "entry",
    [
        {},
        {"__REALTIME_TIMESTAMP": "not-a-number", "MESSAGE_ID": STARTED},
        {"__REALTIME_TIMESTAMP": "5"},
        {"__REALTIME_TIMESTAMP": "5", "CODEGRAPH_SCHEMA": "9"},
        # A repeated field is a list in journalctl's JSON; it must be refused
        # as invalid, not crash the batch and poison the saved cursor.
        {"__REALTIME_TIMESTAMP": "5", "MESSAGE_ID": [STARTED, STARTED]},
        {"__REALTIME_TIMESTAMP": "5", "MESSAGE_ID": [["nested"]]},
    ],
)
def test_a_malformed_entry_is_invalid(entry: dict[str, object]) -> None:
    """Entries without a time, or off the schema, are counted and skipped."""
    current, rejected = _apply(entry)
    assert rejected == [lifecycle.REJECTED_INVALID], "the entry is invalid"
    assert current.counters == {}, "no counter may move"


@pytest.mark.parametrize(
    "entry",
    [
        liveness_entry("engine_probe", 1.0, history="ok"),
        liveness_entry("engine_probe", 1.0, outcome="bogus"),
        liveness_entry("engine_restart", 1.0),
        liveness_entry("engine_restart", 1.0, restart_reason="bogus"),
    ],
    ids=["probe-no-outcome", "probe-bad-outcome", "restart-no-reason", "restart-bad"],
)
def test_a_trusted_record_that_changes_nothing_is_invalid(
    entry: dict[str, object],
) -> None:
    """A record the sampler cannot use is counted rejected, not accepted."""
    current, rejected = _apply(entry)
    assert rejected == [lifecycle.REJECTED_INVALID], "the entry is invalid"
    assert current.counters == {}, "no counter may move"
    assert current.pending is None, "no cause may be recorded"


_ENTRIES = st.lists(
    st.one_of(
        st.builds(lambda t: systemd_entry(STARTED, t), st.floats(0, 1e6)),
        st.builds(lambda t: systemd_entry(STOPPED, t), st.floats(0, 1e6)),
        st.builds(lambda t: systemd_entry(RESTART_SCHEDULED, t), st.floats(0, 1e6)),
        st.builds(
            lambda t: liveness_entry("engine_restart", t, **LIVENESS_RESTART),
            st.floats(0, 1e6),
        ),
        st.builds(lambda t: systemd_entry(FAILURE_RESULT, t), st.floats(0, 1e6)),
    ),
    max_size=40,
)


@given(entries=_ENTRIES)
def test_every_start_has_exactly_one_reason_and_counters_never_fall(
    entries: list[dict[str, object]],
) -> None:
    """Restart reasons partition the starts, whatever order entries arrive in."""
    current = state.State()
    previous: dict[str, dict[str, int]] = {}
    for entry in entries:
        lifecycle.apply_entry(current, entry, TRUST)
        for family, series in previous.items():
            for label, count in series.items():
                assert current.counters[family][label] >= count, (
                    "counters are monotonic"
                )
        previous = {family: dict(series) for family, series in current.counters.items()}
    assert sum(current.value("restarts", r) for r in lifecycle.RESTART_REASONS) == (
        current.value("starts")
    ), "every start is attributed to exactly one reason"
