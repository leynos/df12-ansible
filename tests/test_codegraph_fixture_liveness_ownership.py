"""Property and deadline tests for establishing that a PID names one run.

The ledger is complete only if PID 1's start records match it one for one, so
an unattributed record is accepted only when every earlier run is either listed
once and started once (naming its invocation) or invisible to both sources (the
accepted journal-loss limit). Establishing that costs two timed queries, which
share the read's deadline: neither may start once the budget is spent, and an
attempt that expires keeps the previous real cause.

Run with::

    uv run pytest tests/test_codegraph_fixture_liveness_ownership.py
"""

from __future__ import annotations

import json
import types
import typing as typ

import pytest
from codegraph_fixture_world import (
    INVOCATION,
    fake_timing,
    load_scenario_module,
    ownership,
    start_record,
    timer_show,
)
from hypothesis import given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PID = 8083
START_USEC = 5_000_000
OUTCOME = "outcome=healthy attempt=1"


class Earlier(typ.NamedTuple):
    """One earlier run of the unit, as the two sources might see it."""

    pid: int
    is_listed: bool
    start_count: int
    is_named: bool


@pytest.fixture(name="liveness", scope="module")
def liveness_fixture() -> types.ModuleType:
    """Return the liveness reader module."""
    return load_scenario_module("codegraph_fixture_liveness")


@pytest.fixture(name="history_module", scope="module")
def history_fixture() -> types.ModuleType:
    """Return the run history module."""
    return load_scenario_module("codegraph_fixture_history")


def _late_record() -> str:
    """Render the unattributed outcome record of the run under test.

    Returns
    -------
    str
        One JSON line stamped after the run began, on its own stream.
    """
    return json.dumps({
        "MESSAGE": OUTCOME,
        "_PID": str(PID),
        "_STREAM_ID": "s1",
        "__MONOTONIC_TIMESTAMP": str(START_USEC + 10),
    })


def _environment(
    liveness: types.ModuleType, evidence: object, timing: object | None = None
) -> object:
    """Build a reader environment whose only unit record is the late outcome.

    Returns
    -------
    object
        An ``Environment`` over a scripted journal and the given evidence.
    """

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Answer the indexed query empty and the unit query with the record."""
        del timeout_seconds
        return "" if any(a.startswith("_SYSTEMD") for a in argv) else _late_record()

    return liveness.Environment(
        journal,
        timing or fake_timing().timing,
        run_facts=lambda _i, _t: liveness.RunFacts(PID, START_USEC),
        ownership=evidence,
    )


def _ledger(earlier: list[Earlier]) -> list[tuple[str, int]]:
    """List the ledger rows: the listed earlier runs, then this run.

    Returns
    -------
    list[tuple[str, int]]
        ``(invocation, pid)`` rows.
    """
    rows = [(f"{i:032x}", r.pid) for i, r in enumerate(earlier) if r.is_listed]
    return [*rows, (INVOCATION, PID)]


def _starts(earlier: list[Earlier]) -> list[str]:
    """Render PID 1's start records: each run's count, then this run's one.

    Returns
    -------
    list[str]
        JSON lines, naming an invocation only for runs whose start is named.
    """
    records = [
        start_record(f"{i:032x}" if r.is_named else None, i * 10 + n)
        for i, r in enumerate(earlier)
        for n in range(r.start_count)
    ]
    return [*records, start_record(INVOCATION, 9999)]


def _is_visible_and_consistent(run: Earlier) -> bool:
    """State the oracle for one earlier run, apart from PID sharing.

    Returns
    -------
    bool
        True for a run listed once and started once by name, or one invisible
        to both sources (the accepted journal-loss limit).
    """
    if run.is_listed:
        return run.start_count == 1 and run.is_named
    return run.start_count == 0


_earlier_runs = st.lists(
    st.builds(
        Earlier,
        pid=st.sampled_from([PID, 7000, 7001]),
        is_listed=st.booleans(),
        start_count=st.integers(min_value=0, max_value=2),
        is_named=st.booleans(),
    ),
    max_size=4,
)


def _is_accepted(earlier: list[Earlier], *, is_timer_active: bool) -> bool:
    """State independently whether the late record may be returned.

    Returns
    -------
    bool
        True when every run is consistent, no listed run shares this PID, and
        the timer is stopped.
    """
    shares_pid = any(r.is_listed and r.pid == PID for r in earlier)
    return (
        all(_is_visible_and_consistent(r) for r in earlier)
        and not shares_pid
        and not is_timer_active
    )


@settings(max_examples=300, deadline=None)
@given(earlier=_earlier_runs, is_timer_active=st.booleans())
def test_a_late_record_is_accepted_only_when_sources_agree_one_to_one(
    liveness: types.ModuleType, earlier: list[Earlier], is_timer_active: bool
) -> None:
    """Ledger rows and PID 1 starts must pair off, run by run, whatever the mix."""
    timer = timer_show(ActiveState="active") if is_timer_active else None
    evidence = ownership(_ledger(earlier), starts=_starts(earlier), timer=timer)
    environment = _environment(liveness, evidence)

    if _is_accepted(earlier, is_timer_active=is_timer_active):
        found = liveness.read_outcome(INVOCATION, 100, environment)
        assert found == [OUTCOME], f"refused a consistent history: {found!r}"
    else:
        with pytest.raises(liveness.MissingOutcomeError):
            liveness.read_outcome(INVOCATION, 100, environment)


def _spending(
    world: types.SimpleNamespace, seconds: float, seen: list[float], text: str
) -> cabc.Callable[[float], str]:
    """Build a source that records its cap, spends *seconds* and answers *text*.

    Returns
    -------
    collections.abc.Callable
        A source taking the per-query timeout.
    """

    def source(timeout_seconds: float) -> str:
        """Record the cap and spend time on the scripted clock."""
        seen.append(timeout_seconds)
        assert timeout_seconds > 0, f"query issued with timeout {timeout_seconds}"
        world.clock["now"] += seconds
        return text

    return source


@pytest.mark.parametrize("first_cost", [0.0, 3.0, 9.4])
def test_the_second_ownership_query_gets_only_the_time_left(
    liveness: types.ModuleType, history_module: types.ModuleType, first_cost: float
) -> None:
    """Each query re-reads the remaining time; none gets the first one's budget."""
    world = fake_timing()
    start_caps: list[float] = []
    timer_caps: list[float] = []
    evidence = history_module.Ownership(
        history=lambda: [(INVOCATION, PID)],
        start_records=_spending(
            world, first_cost, start_caps, start_record(INVOCATION)
        ),
        timer_state=_spending(world, 0.0, timer_caps, timer_show()),
    )

    found = liveness.read_outcome(
        INVOCATION, 100, _environment(liveness, evidence, world.timing)
    )

    assert found == [OUTCOME], f"got {found!r}"
    assert timer_caps[0] <= liveness.READ_TIMEOUT_SECONDS - first_cost + 1e-9, (
        f"timer query capped at {timer_caps[0]} after spending {first_cost}"
    )


def test_a_spent_budget_stops_the_second_query_and_keeps_the_last_cause(
    liveness: types.ModuleType, history_module: types.ModuleType
) -> None:
    """The first ownership query using everything leaves the timer unqueried.

    An earlier attempt failed with a real journal error; the expired attempt
    must not replace it with an ownership message.
    """
    world = fake_timing()
    calls = {"unit": 0}
    timer_caps: list[float] = []
    evidence = history_module.Ownership(
        history=lambda: [(INVOCATION, PID)],
        start_records=_spending(world, 100.0, [], start_record(INVOCATION)),
        timer_state=_spending(world, 0.0, timer_caps, timer_show()),
    )

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Fail the first unit query, then answer with the late record."""
        del timeout_seconds
        if any(a.startswith("_SYSTEMD") for a in argv):
            return ""
        calls["unit"] += 1
        if calls["unit"] == 1:
            message = "journalctl exited 1: Failed to open journal"
            raise liveness.JournalQueryError(message)
        return _late_record()

    environment = liveness.Environment(
        journal,
        world.timing,
        run_facts=lambda _i, _t: liveness.RunFacts(PID, START_USEC),
        ownership=evidence,
    )

    with pytest.raises(liveness.MissingOutcomeError) as raised:
        liveness.read_outcome(INVOCATION, 100, environment)

    assert not timer_caps, f"the timer was queried after the deadline: {timer_caps}"
    assert "Failed to open journal" in raised.value.reason, raised.value.reason
    assert "PID ownership" not in raised.value.reason, raised.value.reason


def test_the_ownership_judge_reads_the_budget_before_every_query(
    history_module: types.ModuleType,
) -> None:
    """The budget is a callable, asked afresh before each timed source."""
    asked: list[str] = []
    budgets = iter([5.0, 0.0])

    def start_records(timeout_seconds: float) -> str:
        """Record the first query and its cap."""
        asked.append(f"starts@{timeout_seconds}")
        return start_record(INVOCATION)

    def timer_state(timeout_seconds: float) -> str:
        """Fail the test if the second query is ever issued."""
        asked.append(f"timer@{timeout_seconds}")
        return timer_show()

    sources = history_module.Ownership(
        lambda: [(INVOCATION, PID)], start_records, timer_state
    )

    with pytest.raises(history_module.BudgetExhaustedError):
        history_module.ownership_problem(
            sources, INVOCATION, PID, lambda: next(budgets)
        )

    assert asked == ["starts@5.0"], f"queries issued: {asked}"


_IDS = st.sampled_from(["a" * 32, "b" * 32, "c" * 32])


@settings(max_examples=300, deadline=None)
@given(ledger=st.lists(_IDS, max_size=4), started=st.lists(_IDS, max_size=4))
def test_start_records_pair_off_with_ledger_rows_exactly_when_the_multisets_match(
    history_module: types.ModuleType, ledger: list[str], started: list[str]
) -> None:
    """Equal counts with every ID listed is not enough: duplicates must pair off."""
    history = [(invocation, 100 + index) for index, invocation in enumerate(ledger)]
    text = "\n".join(start_record(i, job) for job, i in enumerate(started, 1))

    problem = history_module.start_records_problem(history, text)

    assert (problem is None) == (sorted(ledger) == sorted(started)), (
        f"ledger {ledger!r} vs starts {started!r} gave {problem!r}"
    )
