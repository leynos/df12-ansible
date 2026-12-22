"""Properties of the restart budget over generated histories and check sequences.

The budget is the check's central safety invariant: whatever the wall clock
does, an unresponsive engine is restarted only while fewer than
``max_restarts`` restarts are recorded within the window. These Hypothesis
properties drive :func:`codegraph_liveness.check.run` through sequences of
checks at arbitrary wall-clock times, so backward and forward steps, corrupt
far-future stamps and interleaved healthy runs are generated rather than
picked. ``tests/test_codegraph_engine_liveness_clock.py`` keeps the named
regression examples.

Wall-clock times and windows are whole seconds, so every comparison the
properties make is exact in floating point.

Run with::

    make test
"""

from __future__ import annotations

import functools
import math
import pathlib
import tempfile
import typing as typ

from codegraph_liveness_support import FakeHost, engine_state, liveness_module, settings
from hypothesis import given
from hypothesis import settings as hypothesis_settings
from hypothesis import strategies as st

budget = liveness_module("budget")
check = liveness_module("check")
exchange = liveness_module("exchange")
policy = liveness_module("policy")

TIMEOUT = exchange.INITIALIZE_TIMEOUT
WALL = st.integers(min_value=0, max_value=10**9).map(float)
WINDOW = st.integers(min_value=1, max_value=10**6).map(float)
CHECKS = st.lists(st.tuples(WALL, st.booleans()), min_size=1, max_size=12)
INITIAL = st.lists(
    st.one_of(WALL, st.floats(min_value=1e9, max_value=1e300)), max_size=5
)


class _MemoryHistory:
    """A restart history held in memory that counts its writes."""

    def __init__(self, restarts: list[float]) -> None:
        """Start from ``restarts``."""
        self.restarts = list(restarts)
        self.writes = 0

    def load(self) -> object:
        """Return the held restarts.

        Returns
        -------
        object
            A ``policy.HistoryRead`` with no problem.
        """
        return policy.HistoryRead(list(self.restarts), None)

    def save(self, history: list[float]) -> bool:
        """Replace the held restarts.

        Returns
        -------
        bool
            Always ``True``.
        """
        self.restarts = list(history)
        self.writes += 1
        return True


def _in_window(history: list[float], now: float, window: float) -> int:
    """Count the restarts less than ``window`` before ``now``, future ones included.

    Returns
    -------
    int
        How many recorded restarts the budget must count at ``now``.
    """
    return sum(1 for stamp in history if now - stamp < window)


class _Budget(typ.NamedTuple):
    """The generated budget a sequence of checks runs under."""

    max_restarts: int
    window: float


class _Step(typ.NamedTuple):
    """One check, and the history before and after it."""

    wall: float
    answers: bool
    before: list[float]
    after: list[float]
    restarts: int
    is_saved: bool


def _check(
    store: _MemoryHistory, config: object, wall: float, *, answers: bool
) -> _Step:
    """Run one check at ``wall`` of an engine that answers or does not.

    Returns
    -------
    _Step
        The check, the history around it and how many restarts it issued.
    """
    before, writes = list(store.restarts), store.writes
    host = FakeHost(states=[engine_state()], probes=[None if answers else TIMEOUT])
    clocks = check.Clocks(
        lambda: 10_000.0, functools.partial(float, wall), host.sleeps.append
    )
    check.run(config, check.Boundaries(host, clocks, host.probe, store))
    return _Step(
        wall,
        answers,
        before,
        list(store.restarts),
        host.restarts,
        store.writes > writes,
    )


def _assert_exact_budget(step: _Step, limits: _Budget, latest: float) -> None:
    """Assert the restart was issued exactly when the window had room."""
    has_room = _in_window(step.before, step.wall, limits.window) < limits.max_restarts
    assert step.restarts == int(not step.answers and has_room), (
        "a restart must be issued exactly when the engine failed with budget left"
    )
    if not step.restarts:
        return
    assert _in_window(step.before, latest, limits.window) < limits.max_restarts, (
        "a backward step must not allow a restart the latest clock refuses"
    )
    assert _in_window(step.after, step.wall, limits.window) <= limits.max_restarts, (
        "the saved window must hold at most the permitted restarts"
    )


def _assert_free_after_a_window(step: _Step, limits: _Budget, last_save: float) -> None:
    """Assert the budget is available once a window has passed since a save."""
    if step.wall < last_save + limits.window:
        return
    assert step.restarts == int(not step.answers and limits.max_restarts > 0), (
        "the budget must be free one window after the last save"
    )


def _assert_no_stamp_ahead(step: _Step) -> None:
    """Assert a save, or judging an unresponsive engine, leaves no future stamp."""
    if step.answers and not step.is_saved:
        return
    assert all(stamp <= step.wall for stamp in step.after), (
        "a saved stamp, or any stamp once an unresponsive engine is judged, "
        "must not be ahead of the check"
    )


@given(
    initial=INITIAL,
    checks=CHECKS,
    max_restarts=st.integers(min_value=0, max_value=4),
    window=WINDOW,
)
def test_the_budget_holds_over_any_sequence_of_checks(
    initial: list[float],
    checks: list[tuple[float, bool]],
    max_restarts: int,
    window: float,
) -> None:
    """Properties of the budget across clock steps.

    - Exact budget: an unresponsive engine is restarted if and only if fewer
      than ``max_restarts`` recorded restarts fall within the window.
    - No gain from a step back: a restart allowed now would also be allowed at
      the latest wall-clock time seen so far.
    - Saved stamps are never ahead: every stamp a check saves is at most that
      check's wall-clock time, and once an unresponsive engine has been judged,
      no recorded stamp is ahead of that check.
    - One-window bound: one window after the last save, an unresponsive engine
      is restarted again.
    """
    store = _MemoryHistory(initial)
    limits = _Budget(max_restarts, window)
    config = settings(attempts=1, max_restarts=max_restarts, restart_window=window)
    latest = -math.inf
    last_save = math.inf
    for wall, answers in checks:
        latest = max(latest, wall)
        step = _check(store, config, wall, answers=answers)
        _assert_exact_budget(step, limits, latest)
        _assert_free_after_a_window(step, limits, last_save)
        _assert_no_stamp_ahead(step)
        last_save = wall if step.is_saved else last_save


@given(
    history=st.lists(st.floats(min_value=0, max_value=10_000, allow_nan=False)),
    now=st.floats(min_value=0, max_value=10_000, allow_nan=False),
    window=st.floats(min_value=0.001, max_value=10_000, allow_nan=False),
)
def test_recent_restarts_keeps_exactly_the_window(
    history: list[float], now: float, window: float
) -> None:
    """Every unexpired entry counts, and a future one counts as made now."""
    kept = policy.recent_restarts(history, now, window)

    assert kept == sorted(kept), "kept restarts must be in time order"
    assert all(stamp <= now and now - stamp < window for stamp in kept), (
        "every kept restart must fall in the window ending now"
    )
    unexpired_past = [
        stamp for stamp in history if stamp <= now and now - stamp < window
    ]
    future = [stamp for stamp in history if stamp > now]
    assert kept == sorted(unexpired_past + [now] * len(future)), (
        "unexpired past restarts must keep their times and future ones must move to now"
    )


# No deadline: each example does file work, so its time tracks machine load.
@hypothesis_settings(deadline=None)
@given(stamps=st.lists(st.floats()))
def test_a_saved_history_loads_back_or_is_named_damaged(stamps: list[float]) -> None:
    """Property: finite stamps round-trip exactly; a non-finite one damages the file.

    The generated stamps include huge values such as ``1e300``, infinities and
    NaN, as corruption or a bad clock could leave them.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = pathlib.Path(directory) / "restarts.json"
        assert budget.save_history(path, stamps), "a writable history must save"
        read = budget.load_history(path)

    if all(math.isfinite(stamp) for stamp in stamps):
        assert read == policy.HistoryRead(stamps, None), (
            "finite stamps must load back unchanged"
        )
    else:
        assert read == policy.HistoryRead([], policy.HistoryProblem.DAMAGED), (
            "a non-finite stamp must make the history damaged"
        )
