"""The restart budget's policy: which recorded restarts still count.

An engine that is wedged again straight after a restart would otherwise be
restarted on every timer run, so the decision counts the restarts recorded
within a window. This module holds that rule and the vocabulary the decision
uses for a history it could not fully read. It performs no I/O:
:mod:`codegraph_liveness.budget` reads and writes the history file and
translates its failures into :class:`HistoryProblem`.
"""

from __future__ import annotations

import enum
import typing as typ


class HistoryProblem(enum.Enum):
    """Why the recorded restarts may be incomplete."""

    DAMAGED = enum.auto()
    """The history exists but does not hold a list of finite restart times."""

    UNREADABLE = enum.auto()
    """The history exists but could not be read."""


class HistoryRead(typ.NamedTuple):
    """The recorded restarts, and why they may be incomplete.

    ``problem`` is ``None`` for a valid or absent history. A history with a
    problem yields no restarts; the decision names the problem in its outcome.
    """

    restarts: list[float]
    problem: HistoryProblem | None


def recent_restarts(history: list[float], now: float, window: float) -> list[float]:
    """Return the restart times that still fall inside the window.

    Parameters
    ----------
    history : list[float]
        Recorded restart times, in wall-clock seconds.
    now : float
        The current wall-clock time.
    window : float
        The window's length in seconds.

    Returns
    -------
    list[float]
        The entries less than ``window`` before ``now``, oldest first. An
        entry in the future, as a backward clock step leaves a genuine restart
        or corruption leaves a bad one, counts as a restart made at ``now``.
        A step back of any size therefore never grants extra restarts. Once the
        decision saves these times, no entry holds the budget spent for more
        than one window of wall-clock time; a failed save, or a further clock
        step, moves that bound.

    Examples
    --------
    >>> recent_restarts([10.0, 50.0, 90.0, 500.0], now=100.0, window=60.0)
    [50.0, 90.0, 100.0]
    """
    return sorted(min(stamp, now) for stamp in history if now - stamp < window)
