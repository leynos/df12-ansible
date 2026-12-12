"""Injectable clock, sleep and bounded polling for the CodeGraph fixture.

Every wait in the fixture's observations takes its time source as a
:class:`Timing` argument, so tests drive a transition at a chosen reading
instead of sleeping, and no module reaches into another's clock.
"""

from __future__ import annotations

import dataclasses
import threading
import time
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@dataclasses.dataclass(frozen=True, slots=True)
class Timing:
    """A monotonic clock and a sleep that share one notion of "now"."""

    now: cabc.Callable[[], float]
    pause: cabc.Callable[[float], None]


def _wait(seconds: float) -> None:
    """Sleep without a busy loop."""
    threading.Event().wait(seconds)


REAL_TIMING = Timing(now=time.monotonic, pause=_wait)


def poll[T](
    attempt: cabc.Callable[[float], T | None],
    timing: Timing,
    *,
    timeout: float,
    interval: float,
) -> T | None:
    """Call *attempt* until it returns a value or *timeout* seconds pass.

    Parameters
    ----------
    attempt
        Receives the absolute deadline on *timing*'s clock, so a slow attempt
        can cap its own queries; returns ``None`` to ask for another try.
    timing
        Clock and sleep used for the whole interval.
    timeout
        Seconds before the poll gives up.
    interval
        Seconds slept between attempts, capped at the time left before the
        deadline.

    Returns
    -------
    T or None
        The first value *attempt* produced, or ``None`` at the deadline. At
        least one attempt is always made, and none starts once the deadline
        has passed.
    """
    deadline = timing.now() + timeout
    while True:
        result = attempt(deadline)
        if result is not None:
            return result
        remaining = deadline - timing.now()
        if remaining <= 0:
            return None
        timing.pause(min(interval, remaining))
        # A real sleep may overshoot, so the deadline is checked again rather
        # than trusting the capped request.
        if timing.now() >= deadline:
            return None
