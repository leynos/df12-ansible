"""Unit tests for the fixture's bounded polling.

``poll`` promises a deadline: an attempt never starts after it, a sleep never
runs past it, and at least one attempt is always made. A scripted clock puts an
attempt just before the deadline, which is where a full-interval sleep would
overrun it.

Run with::

    uv run pytest tests/test_codegraph_fixture_timing.py
"""

from __future__ import annotations

import types

import pytest
from codegraph_fixture_world import fake_timing, load_scenario_module

# Upper bound on attempts or pauses in any test here; a poll that exceeds it
# is not honouring its deadline.
_MAX_CALLS = 50


@pytest.fixture(name="timing_module", scope="module")
def timing_fixture() -> types.ModuleType:
    """Return the timing module."""
    return load_scenario_module("codegraph_fixture_timing")


def _recording(world: types.SimpleNamespace) -> list[float]:
    """Wrap the fake sleep so each requested duration is recorded.

    Returns
    -------
    list[float]
        The requested pauses, in order.
    """
    pauses: list[float] = []
    advance = world.timing.pause

    def pause(seconds: float) -> None:
        """Record the request, then advance the fake clock."""
        pauses.append(seconds)
        # A non-terminating poll would grow this list without bound and exhaust
        # host memory, so stop the test instead.
        if len(pauses) > _MAX_CALLS:
            pytest.fail(f"poll did not stop after {_MAX_CALLS} pauses")
        advance(seconds)

    world.timing = types.SimpleNamespace(now=world.timing.now, pause=pause)
    return pauses


def test_an_attempt_ending_just_before_the_deadline_gets_a_capped_sleep(
    timing_module: types.ModuleType,
) -> None:
    """The sleep stops at the deadline and no attempt starts after it."""
    world = fake_timing()
    pauses = _recording(world)
    seen: list[float] = []

    def attempt(_deadline: float) -> None:
        """Finish at 9.2 s of a 10 s bound, yielding nothing."""
        seen.append(world.clock["now"])
        if len(seen) > _MAX_CALLS:
            pytest.fail(f"poll did not stop after {_MAX_CALLS} attempts")
        # Never move the clock backwards: rewinding it would let a poll that
        # ignores its deadline loop forever.
        world.clock["now"] = max(world.clock["now"], 9.2)

    result = timing_module.poll(attempt, world.timing, timeout=10.0, interval=1.0)

    assert result is None, "nothing was found"
    assert seen == [0.0], f"an attempt started after the deadline: {seen}"
    assert pauses == [pytest.approx(0.8)], f"the sleep was not capped: {pauses}"
    assert world.clock["now"] == pytest.approx(10.0), "slept past the deadline"


def test_no_attempt_starts_after_a_sleep_that_overshoots(
    timing_module: types.ModuleType,
) -> None:
    """A real sleep can oversleep; the deadline is checked again afterwards."""
    clock = {"now": 0.0}
    seen: list[float] = []

    def attempt(_deadline: float) -> None:
        """Take 1 s and yield nothing."""
        seen.append(clock["now"])
        if len(seen) > _MAX_CALLS:
            pytest.fail(f"poll did not stop after {_MAX_CALLS} attempts")
        clock["now"] += 1.0

    def oversleeping_pause(seconds: float) -> None:
        """Sleep a whole second longer than asked."""
        clock["now"] += seconds + 1.0

    timing = timing_module.Timing(lambda: clock["now"], oversleeping_pause)

    result = timing_module.poll(attempt, timing, timeout=2.5, interval=0.5)

    assert result is None, f"nothing was found, yet poll returned {result!r}"
    assert all(started < 2.5 for started in seen), f"late attempt in {seen}"


def test_a_full_interval_is_slept_when_the_deadline_is_far(
    timing_module: types.ModuleType,
) -> None:
    """Capping applies only near the deadline; otherwise the interval is slept."""
    world = fake_timing()
    pauses = _recording(world)
    calls = {"count": 0}

    def attempt(_deadline: float) -> str | None:
        """Succeed on the third try."""
        calls["count"] += 1
        return "found" if calls["count"] == 3 else None

    result = timing_module.poll(attempt, world.timing, timeout=10.0, interval=1.0)

    assert result == "found", f"got {result!r}"
    assert pauses == [1.0, 1.0], f"pauses were {pauses}"


@pytest.mark.parametrize("timeout", [0.0, -1.0])
def test_one_attempt_is_always_made_and_no_sleep_follows_a_spent_deadline(
    timing_module: types.ModuleType, timeout: float
) -> None:
    """The one-attempt guarantee survives a deadline that is already past."""
    world = fake_timing()
    pauses = _recording(world)
    calls = {"count": 0}

    def attempt(_deadline: float) -> None:
        """Count the call and yield nothing."""
        calls["count"] += 1
        if calls["count"] > _MAX_CALLS:
            pytest.fail(f"poll did not stop after {_MAX_CALLS} attempts")

    result = timing_module.poll(attempt, world.timing, timeout=timeout, interval=1.0)

    assert result is None, f"nothing was found, yet poll returned {result!r}"
    assert calls["count"] == 1, f"attempts: {calls['count']}"
    assert not pauses, f"slept after the deadline: {pauses}"
