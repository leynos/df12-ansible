"""Classify session evidence for the installed ``lody-session-report``.

Every flag keeps unknown evidence explicit rather than substituting session
age. A pending turn with an unavailable history lookup is unknown, not
delivered; a run without a retained finish is unknown, not successful.
"""

import dataclasses
import datetime as dt

import lody_session_report_evidence as evidence_api
import lody_session_report_lody as lody_api
import lody_session_report_merge as merge_api

ACTIVE = frozenset({"running", "initializing", "resuming", "waiting"})


@dataclasses.dataclass(frozen=True, slots=True)
class _TurnEvidence:
    """The active turn's start, end and error evidence."""

    started: dt.datetime | None
    estimated: bool
    ended: dt.datetime | None
    error: bool
    completed: bool
    outcome: str
    error_text: str


def classify(
    meta: dict,
    turn: merge_api.Turn | None,
    now: dt.datetime,
    minutes: float,
) -> dict[str, object]:
    """Keep unknown evidence explicit rather than substituting session age.

    Parameters
    ----------
    meta : dict
        Session record with its history evidence attached.
    turn : merge_api.Turn | None
        Latest retained turn for this session, when logs supplied one.
    now : datetime
        Collection time used for every age.
    minutes : float
        Inactivity threshold in minutes.

    Returns
    -------
    dict[str, object]
        One report row with its state, ages and evidence flags.
    """
    state = _session_state(meta)
    active = state in ACTIVE
    turn = _matching_turn(meta, turn, active=active)
    evidence = _turn_evidence(meta, turn, state, active=active)
    pending = evidence_api.pending_evidence(meta, state, now, minutes)
    ages = evidence_api.Ages(
        turn=evidence_api.seconds_since(now, evidence.started),
        history=evidence_api.seconds_since(
            now, lody_api.timestamp(meta.get("last_history"))
        ),
    )
    history = evidence_api.history_evidence(meta, ages, minutes, active=active)
    return {
        "id": meta["id"],
        "workspace": meta["workspace"],
        "repository": meta.get("repoFullName", "local"),
        "title": meta.get("title", ""),
        "state": state,
        "active": active,
        "duration_seconds": ages.turn,
        "duration_estimated_from_prompt": evidence.estimated,
        "last_history": meta.get("last_history"),
        "history_age_seconds": ages.history,
        "history_available": meta.get("history_available", False),
        "latest_user_in_history": meta.get("latest_user_in_history"),
        "orphaned_turn": pending.orphaned,
        "pending_user_turn_id": pending.turn_id,
        "pending_turn_age_seconds": pending.age_seconds,
        "missing_history": history.missing,
        "stale_history": history.stale,
        "latest_turn_error": evidence.error,
        "error": evidence.error_text,
        "completed": evidence.completed and not pending.orphaned,
        "ended_at": evidence.ended.isoformat() if evidence.ended else None,
        "completion_age_seconds": _completion_age(now, evidence),
        "outcome": evidence.outcome,
    }


def _session_state(meta: dict) -> str:
    """Read the session's status type, treating a malformed status as unknown.

    Parameters
    ----------
    meta : dict
        Session record.

    Returns
    -------
    str
        The status type, or ``unknown`` when the record carries none.
    """
    status = meta.get("status", {})
    value = status.get("type", "unknown") if isinstance(status, dict) else "unknown"
    return value if isinstance(value, str) else "unknown"


def _matching_turn(
    meta: dict,
    turn: merge_api.Turn | None,
    *,
    active: bool,
) -> merge_api.Turn | None:
    """Discard a turn that belongs to a different user message.

    Parameters
    ----------
    meta : dict
        Session record naming the expected message.
    turn : merge_api.Turn | None
        Candidate latest turn.
    active : bool
        Whether the session is active, which selects the expected message.

    Returns
    -------
    merge_api.Turn | None
        The turn when it belongs to the expected message, otherwise ``None``.
    """
    expected = (
        meta.get("processingUserMsgId") if active else meta.get("latestUserMsgId")
    )
    if turn is None:
        return None
    if not expected:
        return turn
    return None if turn.turn != expected else turn


def _turn_evidence(
    meta: dict,
    turn: merge_api.Turn | None,
    state: str,
    *,
    active: bool,
) -> _TurnEvidence:
    """Collect the active turn's start, end and error evidence.

    Parameters
    ----------
    meta : dict
        Session record holding the prompt fallback timestamp.
    turn : merge_api.Turn | None
        Latest turn for this session, when logs supplied one.
    state : str
        Session status type.
    active : bool
        Whether the session is active.

    Returns
    -------
    _TurnEvidence
        The turn's timing, outcome and failure evidence.
    """
    started = turn.started if turn else None
    estimated = False
    if active and started is None:
        started = lody_api.timestamp(meta.get("prompt_time"))
        estimated = started is not None
    ended = turn.ended if turn else None
    error = _has_error(turn, ended)
    return _TurnEvidence(
        started=started,
        estimated=estimated,
        ended=ended,
        error=error,
        completed=_completed(state, turn, ended),
        outcome=turn.outcome if turn else "unknown",
        error_text=_error_text(turn, error=error),
    )


def _has_error(turn: merge_api.Turn | None, ended: dt.datetime | None) -> bool:
    """Report whether a finished turn failed.

    Parameters
    ----------
    turn : merge_api.Turn | None
        Turn under assessment.
    ended : datetime | None
        Finish timestamp, absent while the turn is unfinished.

    Returns
    -------
    bool
        Whether the finished turn carries an error outcome.
    """
    if turn is None or ended is None:
        return False
    return turn.failed or turn.outcome in merge_api.FAILED


def _completed(
    state: str,
    turn: merge_api.Turn | None,
    ended: dt.datetime | None,
) -> bool:
    """Report whether an idle session's latest turn completed.

    Parameters
    ----------
    state : str
        Session status type.
    turn : merge_api.Turn | None
        Turn under assessment.
    ended : datetime | None
        Finish timestamp, absent while the turn is unfinished.

    Returns
    -------
    bool
        Whether the turn finished with a completed outcome.
    """
    if turn is None or ended is None:
        return False
    return state == "idle" and turn.outcome == "completed"


def _error_text(turn: merge_api.Turn | None, *, error: bool) -> str:
    """Render the failure text only for a turn proven to have failed.

    Parameters
    ----------
    turn : merge_api.Turn | None
        Turn under assessment.
    error : bool
        Whether the turn failed.

    Returns
    -------
    str
        The turn's error or outcome, or an empty string when it did not fail.
    """
    if turn is None or not error:
        return ""
    return turn.error or turn.outcome


def _completion_age(
    now: dt.datetime,
    evidence: _TurnEvidence,
) -> float | None:
    """Return the elapsed time since a completed turn ended.

    Parameters
    ----------
    now : datetime
        Collection time.
    evidence : _TurnEvidence
        The turn's timing and completion evidence.

    Returns
    -------
    float | None
        Seconds since the completion, or ``None`` when it did not complete.
    """
    if not evidence.completed or evidence.ended is None:
        return None
    return (now - evidence.ended).total_seconds()
