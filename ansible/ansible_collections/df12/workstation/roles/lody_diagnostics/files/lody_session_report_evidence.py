"""Derive pending and history evidence for ``lody-session-report`` rows.

Each assessment keeps unknown evidence explicit. A pending turn with an
unavailable history lookup is unknown rather than delivered, and a history that
was never available is unknown rather than stale.
"""

import dataclasses
import datetime as dt

import lody_session_report_lody as lody_api


@dataclasses.dataclass(frozen=True, slots=True)
class PendingEvidence:
    """An idle session's undelivered user turn, when one exists."""

    turn_id: object
    age_seconds: float | None
    orphaned: bool


@dataclasses.dataclass(frozen=True, slots=True)
class Ages:
    """Elapsed seconds for the active turn and its newest visible history."""

    turn: float | None
    history: float | None


@dataclasses.dataclass(frozen=True, slots=True)
class HistoryEvidence:
    """Whether an active session's visible history is missing or stale."""

    missing: bool
    stale: bool


def pending_evidence(
    meta: dict,
    state: str,
    now: dt.datetime,
    minutes: float,
) -> PendingEvidence:
    """Collect an idle session's undelivered user turn.

    Parameters
    ----------
    meta : dict
        Session record with its message identifiers.
    state : str
        Session status type.
    now : datetime
        Collection time used for the pending age.
    minutes : float
        Inactivity threshold in minutes.

    Returns
    -------
    PendingEvidence
        The pending message id, its age and whether it is orphaned.
    """
    turn_id = meta.get("latestUserMsgId")
    if not is_pending(state, turn_id, meta.get("lastHandledUserMsgId")):
        return PendingEvidence(None, None, orphaned=False)
    age = seconds_since(now, lody_api.timestamp(meta.get("lastMessageAt")))
    return PendingEvidence(turn_id, age, orphaned=is_orphaned(meta, age, minutes))


def is_pending(state: str, turn_id: object, handled: object) -> bool:
    """Report whether an idle session holds an unhandled user message.

    Parameters
    ----------
    state : str
        Session status type.
    turn_id : object
        Latest user message identifier.
    handled : object
        Last handled user message identifier.

    Returns
    -------
    bool
        Whether the latest user message has not been handled.
    """
    if state != "idle" or not turn_id:
        return False
    return turn_id != handled


def is_orphaned(meta: dict, age: float | None, minutes: float) -> bool:
    """Report whether a pending message is provably missing from history.

    Parameters
    ----------
    meta : dict
        Session record with its history evidence.
    age : float | None
        Age of the pending message in seconds.
    minutes : float
        Inactivity threshold in minutes.

    Returns
    -------
    bool
        Whether the message is absent from an available history for longer
        than the threshold.
    """
    blocked = (
        not _history_available(meta) or meta.get("latest_user_in_history") is not False
    )
    return _finding(age, minutes, blocked=blocked)


def _history_available(meta: dict) -> bool:
    """Report whether the session's history lookup succeeded.

    Parameters
    ----------
    meta : dict
        Session record with its history evidence.

    Returns
    -------
    bool
        Whether a history lookup produced evidence.
    """
    return bool(meta.get("history_available"))


def _finding(
    age: float | None,
    minutes: float,
    *,
    blocked: bool,
) -> bool:
    """Report whether a known age supports a finding.

    Parameters
    ----------
    age : float | None
        Elapsed seconds under assessment.
    minutes : float
        Inactivity threshold in minutes.
    blocked : bool
        Whether the evidence cannot support the finding.

    Returns
    -------
    bool
        Whether the age is known, unblocked, and older than the threshold.
    """
    if blocked:
        return False
    if age is None:
        return False
    return age > minutes * 60


def is_stale(age: float | None, minutes: float) -> bool:
    """Report whether a known history age exceeds the inactivity threshold.

    Parameters
    ----------
    age : float | None
        Elapsed seconds since the newest visible history.
    minutes : float
        Inactivity threshold in minutes.

    Returns
    -------
    bool
        Whether the age is known and older than the threshold.
    """
    return _finding(age, minutes, blocked=False)


def missing_history(meta: dict, duration: float | None, minutes: float) -> bool:
    """Report whether an available history holds no visible output.

    Parameters
    ----------
    meta : dict
        Session record with its history evidence.
    duration : float | None
        Age of the active turn in seconds.
    minutes : float
        Inactivity threshold in minutes.

    Returns
    -------
    bool
        Whether the history is available, empty, and older than the threshold.
    """
    blocked = not _history_available(meta) or bool(meta.get("history_present"))
    return _finding(duration, minutes, blocked=blocked)


def history_evidence(
    meta: dict,
    ages: Ages,
    minutes: float,
    *,
    active: bool,
) -> HistoryEvidence:
    """Assess an active session's visible history for absence or silence.

    Parameters
    ----------
    meta : dict
        Session record with its history evidence.
    ages : Ages
        Elapsed seconds for the turn and its newest history.
    minutes : float
        Inactivity threshold in minutes.
    active : bool
        Whether the session is active.

    Returns
    -------
    HistoryEvidence
        Whether visible history is missing or silent for too long.
    """
    if not active:
        return HistoryEvidence(missing=False, stale=False)
    return HistoryEvidence(
        missing=missing_history(meta, ages.turn, minutes),
        stale=is_stale(ages.history, minutes),
    )


def seconds_since(now: dt.datetime, stamp: dt.datetime | None) -> float | None:
    """Return elapsed seconds, preserving an absent timestamp as unknown.

    Parameters
    ----------
    now : datetime
        Collection time.
    stamp : datetime | None
        Timestamp to compare, absent when no evidence supplied one.

    Returns
    -------
    float | None
        Elapsed seconds, or ``None`` when the timestamp is unknown.
    """
    return (now - stamp).total_seconds() if stamp else None
