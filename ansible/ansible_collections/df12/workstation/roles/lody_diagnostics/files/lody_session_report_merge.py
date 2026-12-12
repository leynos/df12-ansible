"""Reconstruct visible turns for the installed ``lody-session-report``.

The module merges indexed lifecycle evidence per session. Each turn keeps its
own identity, so a late finish for an old turn cannot override a newer turn's
state, and a missing finish stays pending rather than becoming a success.
"""

import dataclasses
import datetime as dt
import json
import re

FAILED = frozenset({
    "unhandled-error-recorded",
    "halted-session_init-failed",
    "halted-session_restore-failed",
    "error",
    "failed",
})
TURN = re.compile(
    r"(?:turnId=assistant:|userTurnId=)([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})"
)
ERROR_VALUE = re.compile(r'error=("(?:\\.|[^"\\])*")')
OUTCOME = re.compile(r"\boutcome=([^\s]+)")
START_MARKER = "start name=execution.visible_turn "
END_MARKER = "end name=execution.visible_turn "


@dataclasses.dataclass(slots=True)
class Turn:
    """One visible assistant turn and the evidence collected for it."""

    session: str
    turn: str
    seen: dt.datetime
    started: dt.datetime | None = None
    ended: dt.datetime | None = None
    outcome: str = "pending"
    error: str = ""
    failed: bool = False


@dataclasses.dataclass(slots=True)
class _TurnIndex:
    """Turns keyed by session and turn id, plus the latest turn per session."""

    turns: dict[tuple[str, str], Turn] = dataclasses.field(default_factory=dict)
    latest: dict[str, Turn] = dataclasses.field(default_factory=dict)


def merge_turns(
    events: list[tuple[dt.datetime, str, str]],
) -> dict[str, Turn]:
    """Merge lifecycle events into the latest turn of each session.

    Parameters
    ----------
    events : list[tuple[datetime, str, str]]
        Timestamp, session id and line for each indexed event.

    Returns
    -------
    dict[str, Turn]
        The latest visible turn for each session with retained evidence.
    """
    index = _TurnIndex()
    for stamp, sid, line in sorted(events):
        item = _tracked_turn(stamp, sid, line, index)
        if item is not None:
            _apply_event(item, stamp, line)
    return index.latest


def _tracked_turn(
    stamp: dt.datetime,
    sid: str,
    line: str,
    index: _TurnIndex,
) -> Turn | None:
    """Return the turn a line belongs to, registering a new turn identity.

    Parameters
    ----------
    stamp : datetime
        Event timestamp used to seed a turn's first sighting.
    sid : str
        Session identifier the event names.
    line : str
        The lifecycle line.
    index : _TurnIndex
        Turns already seen, and the latest turn per session.

    Returns
    -------
    Turn | None
        The turn the line applies to, or ``None`` when it names no known turn.
    """
    match = TURN.search(line)
    if match is None:
        return index.latest.get(sid)
    item = index.turns.setdefault((sid, match[1]), Turn(sid, match[1], stamp))
    if START_MARKER in line:
        item.started = item.started or stamp
    _promote_latest(sid, item, index)
    return item


def _promote_latest(sid: str, item: Turn, index: _TurnIndex) -> None:
    """Record a turn as the session's latest when its key is newer.

    Parameters
    ----------
    sid : str
        Session identifier the turn belongs to.
    item : Turn
        Candidate latest turn.
    index : _TurnIndex
        Turns already seen, and the latest turn per session.
    """
    current = index.latest.get(sid)
    if current is None or _promotion_key(item) > _promotion_key(current):
        index.latest[sid] = item


def _promotion_key(turn: Turn) -> dt.datetime:
    """Return the timestamp that orders a turn against its successor.

    Parameters
    ----------
    turn : Turn
        Turn whose ordering key is needed.

    Returns
    -------
    datetime
        The turn's start when known, otherwise its first sighting.
    """
    return turn.started or turn.seen


def _apply_event(item: Turn, stamp: dt.datetime, line: str) -> None:
    """Apply one non-identity event to its turn, without inventing evidence.

    Parameters
    ----------
    item : Turn
        Turn the event belongs to.
    stamp : datetime
        Event timestamp, used when the event finishes the turn.
    line : str
        The lifecycle line.
    """
    _apply_error(item, line)
    _apply_finish(item, stamp, line)


def _apply_error(item: Turn, line: str) -> None:
    """Record an error message carried by the line.

    Parameters
    ----------
    item : Turn
        Turn the event belongs to.
    line : str
        The lifecycle line.
    """
    match = ERROR_VALUE.search(line)
    if match is None:
        return
    try:
        item.error = json.loads(match[1])
    except ValueError:
        return


def _apply_finish(item: Turn, stamp: dt.datetime, line: str) -> None:
    """Record a finish, its outcome, and whether it failed.

    Parameters
    ----------
    item : Turn
        Turn the event belongs to.
    stamp : datetime
        Event timestamp recorded as the end.
    line : str
        The lifecycle line.
    """
    if END_MARKER not in line:
        return
    outcome = OUTCOME.search(line)
    if outcome is None:
        return
    item.ended, item.outcome = stamp, outcome[1]
    item.failed = outcome[1] in FAILED or " status=error " in line
