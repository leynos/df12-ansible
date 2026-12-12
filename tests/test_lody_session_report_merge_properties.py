"""Check turn-merge invariants over generated event sequences.

``merge_turns`` sorts its input, so the only thing that may influence the
result is the evidence itself. These properties pin that order independence and
the late-finish rule that keeps an old turn's finish from replacing a newer
turn's state.
"""

from __future__ import annotations

import datetime as dt

from hypothesis import given
from hypothesis import strategies as st
from lody_diagnostics_import import load

MERGE = load("lody_session_report_merge")["lody_session_report_merge"]

BASE = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
SESSIONS = ("11111111-1111-1111-1111-111111111111",)
TURNS = (
    "22222222-2222-2222-2222-222222222222",
    "33333333-3333-3333-3333-333333333333",
)


def _start(stamp: dt.datetime, session: str, turn: str) -> tuple:
    """Build a turn-start event."""
    line = (
        "start name=execution.visible_turn status=ok "
        f"sessionId={session} userTurnId={turn}"
    )
    return stamp, session, line


def _end(
    stamp: dt.datetime,
    session: str,
    turn: str,
    *,
    outcome: str = "completed",
) -> tuple:
    """Build a turn-end event with the requested outcome."""
    status = "error" if outcome in MERGE.FAILED else "ok"
    line = (
        f"end name=execution.visible_turn status={status} "
        f"sessionId={session} userTurnId={turn} outcome={outcome}"
    )
    return stamp, session, line


EVENTS = st.lists(
    st.tuples(
        st.integers(0, 20),
        st.sampled_from(SESSIONS),
        st.sampled_from(TURNS),
    ),
    max_size=8,
)


def _materialise(rows: list[tuple[int, str, str]]) -> list[tuple]:
    """Turn generated rows into concrete events with stable times."""
    events = []
    for index, (second, session, turn) in enumerate(rows):
        stamp = BASE + dt.timedelta(seconds=second)
        # Alternating starts and ends keeps both identity and finish evidence in
        # play without letting the generator grow an unbounded sequence.
        events.append(
            _start(stamp, session, turn)
            if index % 2 == 0
            else _end(stamp, session, turn)
        )
    return events


def _summary(turns: dict) -> dict[str, tuple]:
    """Reduce a merge result to its comparable per-session facts."""
    return {
        session: (turn.turn, turn.started, turn.ended, turn.outcome, turn.failed)
        for session, turn in turns.items()
    }


@given(rows=EVENTS, data=st.data())
def test_merge_result_is_independent_of_input_order(
    rows: list[tuple[int, str, str]],
    data: st.DataObject,
) -> None:
    """Sorting the evidence means permutation cannot change the verdict."""
    events = _materialise(rows)
    expected = _summary(MERGE.merge_turns(events))

    shuffled = data.draw(st.permutations(events))

    assert _summary(MERGE.merge_turns(list(shuffled))) == expected, (
        "the merged turns must not depend on the input order"
    )


@given(
    old_error_second=st.integers(0, 5),
    new_start_second=st.integers(6, 10),
    late_finish_second=st.integers(11, 20),
)
def test_late_finish_keeps_the_newer_turn_pending(
    old_error_second: int,
    new_start_second: int,
    late_finish_second: int,
) -> None:
    """An old turn's finish must not replace a newer turn's state."""
    session = SESSIONS[0]
    old_turn, new_turn = TURNS
    events = [
        _start(BASE + dt.timedelta(seconds=old_error_second), session, old_turn),
        _start(BASE + dt.timedelta(seconds=new_start_second), session, new_turn),
        _end(
            BASE + dt.timedelta(seconds=late_finish_second),
            session,
            old_turn,
            outcome="failed",
        ),
    ]

    latest = MERGE.merge_turns(events)[session]

    assert latest.turn == new_turn, "the newest started turn stays latest"
    assert latest.ended is None, "the late finish belongs to the older turn"
    assert latest.outcome == "pending", "the newer turn has no terminal event"
    assert not latest.failed, "the older turn's failure must not transfer"


@given(second=st.integers(0, 20))
def test_an_unfinished_turn_stays_pending(second: int) -> None:
    """A start without a finish never becomes a success or a failure."""
    session, turn = SESSIONS[0], TURNS[0]

    latest = MERGE.merge_turns([
        _start(BASE + dt.timedelta(seconds=second), session, turn)
    ])[session]

    assert latest.outcome == "pending", "an unfinished turn has no outcome"
    assert not latest.failed, "an unfinished turn has not failed"


def test_merge_of_no_events_is_empty() -> None:
    """No retained evidence means no turn, not an invented one."""
    assert MERGE.merge_turns([]) == {}, "no evidence means no turn"
