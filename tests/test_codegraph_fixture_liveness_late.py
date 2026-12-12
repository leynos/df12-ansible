"""Unit tests for liveness reads that race journald and the unit's exit.

A CI run showed the oneshot's stdout record reaching journald after the unit
had already deactivated: ``journalctl -u`` listed it, but neither the
``_SYSTEMD_INVOCATION_ID`` query nor the invocation-filtered fallback did, and
the retry loop then issued a query with a negative timeout. These pin both
fixes with a scripted journal and clock.

Run with::

    uv run pytest tests/test_codegraph_fixture_liveness_late.py
"""

from __future__ import annotations

import collections.abc as cabc
import json
import subprocess
import types

import pytest
from codegraph_fixture_world import (
    INVOCATION,
    fake_timing,
    load_scenario_module,
    ownership,
)

MAIN_PID = 8083
OTHER_PID = 9999
START_USEC = 5_000_000


@pytest.fixture(name="liveness", scope="module")
def liveness_fixture() -> types.ModuleType:
    """Return the liveness reader module."""
    return load_scenario_module("codegraph_fixture_liveness")


def _stream_record(**fields: str) -> str:
    """Render a stdout-stream record as journalctl prints it in JSON.

    Returns
    -------
    str
        One JSON line carrying the outcome message and *fields*.
    """
    stamped = {
        "__MONOTONIC_TIMESTAMP": str(START_USEC + 10),
        "_STREAM_ID": "s1",
        **fields,
    }
    return json.dumps({"MESSAGE": "outcome=healthy attempt=1", **stamped})


def _journal_with(unit_records: str) -> cabc.Callable[[list[str], float], str]:
    """Answer the indexed query empty and the unit query with *unit_records*.

    Returns
    -------
    collections.abc.Callable
        A journal with the reader's ``(argv, timeout_seconds)`` signature.
    """

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Answer one journalctl invocation."""
        del timeout_seconds
        return "" if any(a.startswith("_SYSTEMD") for a in argv) else unit_records

    return journal


def _read(
    liveness: types.ModuleType,
    unit_records: str,
    facts: tuple[int, int] | None = (MAIN_PID, START_USEC),
) -> list[str]:
    """Read with the unit's ExecMainPID and start time scripted.

    Returns
    -------
    list[str]
        The outcome lines.
    """
    environment = liveness.Environment(
        _journal_with(unit_records),
        fake_timing().timing,
        run_facts=lambda _invocation, _timeout: (
            liveness.RunFacts(*facts) if facts else None
        ),
        ownership=ownership([(INVOCATION, MAIN_PID)]),
    )
    return liveness.read_outcome(INVOCATION, 100, environment)


def test_a_late_record_with_no_invocation_id_is_found_by_pid(
    liveness: types.ModuleType,
) -> None:
    """A stdout record that reaches the journal with no invocation ID is found."""
    outcome = _read(liveness, _stream_record(_PID=str(MAIN_PID)))

    assert outcome == ["outcome=healthy attempt=1"], f"got {outcome!r}"


@pytest.mark.parametrize(
    "fields",
    [
        {"_PID": str(OTHER_PID)},
        {"_PID": str(MAIN_PID), "_SYSTEMD_INVOCATION_ID": "e" * 32},
        {"_PID": str(MAIN_PID), "INVOCATION_ID": "e" * 32},
        {},
    ],
)
def test_a_record_of_another_pid_or_invocation_is_rejected(
    liveness: types.ModuleType, fields: dict[str, str]
) -> None:
    """A stale record, or one that conflicts with the run, is never accepted."""
    with pytest.raises(liveness.MissingOutcomeError):
        _read(liveness, _stream_record(**fields))


def test_a_reused_pid_from_an_earlier_run_is_rejected(
    liveness: types.ModuleType,
) -> None:
    """A record of the same PID that predates this run's start is not its own."""
    earlier = _stream_record(
        _PID=str(MAIN_PID), __MONOTONIC_TIMESTAMP=str(START_USEC - 1)
    )
    with pytest.raises(liveness.MissingOutcomeError):
        _read(liveness, earlier)


def test_an_unstamped_unattributed_record_is_rejected(
    liveness: types.ModuleType,
) -> None:
    """Without a timestamp the record cannot be placed after the run's start."""
    unstamped = json.dumps({
        "MESSAGE": "outcome=healthy attempt=1",
        "_PID": str(MAIN_PID),
    })
    with pytest.raises(liveness.MissingOutcomeError):
        _read(liveness, unstamped)


def test_the_pid_fallback_needs_a_known_main_pid(liveness: types.ModuleType) -> None:
    """Without a trustworthy ExecMainPID, an unattributed record is not accepted."""
    with pytest.raises(liveness.MissingOutcomeError):
        _read(liveness, _stream_record(_PID=str(MAIN_PID)), facts=None)


def test_no_query_is_issued_with_a_nonpositive_timeout(
    liveness: types.ModuleType,
) -> None:
    """A pause that overshoots the deadline must not leak a negative timeout."""
    world = fake_timing()
    timeouts: list[float] = []

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Record the cap and spend as much as a slow journald would."""
        del argv
        timeouts.append(timeout_seconds)
        assert timeout_seconds > 0, f"query issued with timeout {timeout_seconds}"
        world.clock["now"] += min(4.75, timeout_seconds)
        return ""

    with pytest.raises(liveness.MissingOutcomeError):
        liveness.read_outcome(
            INVOCATION, 100, liveness.Environment(journal, world.timing)
        )

    assert timeouts, "the read must have tried"


def test_the_reported_cause_is_the_last_one_not_a_stale_timeout(
    liveness: types.ModuleType,
) -> None:
    """A timeout followed by clean empty answers must not be blamed at the end."""
    calls = {"n": 0}

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Time out once, then answer nothing."""
        del timeout_seconds
        calls["n"] += 1
        if calls["n"] == 1:
            raise subprocess.TimeoutExpired(argv, 5)
        return ""

    with pytest.raises(liveness.MissingOutcomeError) as raised:
        liveness.read_outcome(
            INVOCATION, 100, liveness.Environment(journal, fake_timing().timing)
        )

    assert "timed out" not in raised.value.reason, raised.value.reason
    assert "no matching record" in raised.value.reason, raised.value.reason


@pytest.mark.parametrize("read_cost", [0.3, 0.7, 1.9, 4.4])
def test_the_budget_is_read_once_per_command(
    liveness: types.ModuleType, read_cost: float
) -> None:
    """Crossing the deadline between the check and the call must not leak a timeout.

    Every clock read costs time, so a check followed by a second read for the
    command's cap can disagree about whether any budget is left.
    """
    clock = {"now": 0.0}

    def now() -> float:
        """Read the clock, which advances on every read."""
        clock["now"] += read_cost
        return clock["now"]

    timing = types.SimpleNamespace(
        now=now, pause=lambda s: clock.__setitem__("now", clock["now"] + s)
    )
    timeouts: list[float] = []

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Record the cap handed to the command."""
        del argv
        timeouts.append(timeout_seconds)
        assert timeout_seconds > 0, f"timeout {timeout_seconds} at {clock['now']}"
        return ""

    with pytest.raises(liveness.MissingOutcomeError):
        liveness.read_outcome(INVOCATION, 100, liveness.Environment(journal, timing))


def test_an_attempt_that_expires_keeps_the_previous_real_cause(
    liveness: types.ModuleType,
) -> None:
    """Running out of budget is not evidence that nothing matched."""
    world = fake_timing()

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Time out slowly, using almost the whole budget."""
        del timeout_seconds
        world.clock["now"] += 9.5
        raise subprocess.TimeoutExpired(argv, 5)

    with pytest.raises(liveness.MissingOutcomeError) as raised:
        liveness.read_outcome(
            INVOCATION, 100, liveness.Environment(journal, world.timing)
        )

    assert "timed out" in raised.value.reason, raised.value.reason


@pytest.mark.parametrize(
    ("fields", "is_accepted"),
    [
        ({"_SYSTEMD_INVOCATION_ID": INVOCATION, "INVOCATION_ID": "e" * 32}, False),
        ({"_SYSTEMD_INVOCATION_ID": "e" * 32, "INVOCATION_ID": INVOCATION}, False),
        ({"_SYSTEMD_INVOCATION_ID": INVOCATION, "INVOCATION_ID": INVOCATION}, True),
        ({"_SYSTEMD_INVOCATION_ID": INVOCATION}, True),
    ],
)
def test_records_whose_two_invocation_fields_disagree_are_rejected(
    liveness: types.ModuleType, fields: dict[str, str], is_accepted: bool
) -> None:
    """Either field matching is not enough when the other contradicts it."""
    if is_accepted:
        assert _read(liveness, _stream_record(**fields)), "must be accepted"
    else:
        with pytest.raises(liveness.MissingOutcomeError):
            _read(liveness, _stream_record(**fields))


def test_the_indexed_query_enforces_the_all_fields_rule(
    liveness: types.ModuleType,
) -> None:
    """A record the indexed query returns can still name another invocation."""
    conflicting = _stream_record(
        _SYSTEMD_INVOCATION_ID=INVOCATION, INVOCATION_ID="e" * 32
    )

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Answer the indexed query with the conflicting record only."""
        del timeout_seconds
        return conflicting if any(a.startswith("_SYSTEMD") for a in argv) else ""

    with pytest.raises(liveness.MissingOutcomeError):
        liveness.read_outcome(
            INVOCATION,
            100,
            liveness.Environment(journal, fake_timing().timing),
        )


def test_the_indexed_query_still_accepts_a_consistent_record(
    liveness: types.ModuleType,
) -> None:
    """The structured indexed path accepts a record whose fields agree."""
    record = _stream_record(_SYSTEMD_INVOCATION_ID=INVOCATION, INVOCATION_ID=INVOCATION)

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Answer the indexed query only."""
        del timeout_seconds
        return record if any(a.startswith("_SYSTEMD") for a in argv) else ""

    environment = liveness.Environment(journal, fake_timing().timing)
    found = liveness.read_outcome(INVOCATION, 100, environment)
    assert found == ["outcome=healthy attempt=1"], f"got {found!r}"
