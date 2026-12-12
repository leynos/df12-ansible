"""Read visible session history for the installed ``lody-session-report``.

History age combines Lody's visible assistant entries with the local agent
transcript, because a history-entry timestamp does not advance during streamed
updates. Metadata records, heartbeats and tool bookkeeping are excluded, so an
absent signal stays unknown rather than being read as a fresh one.
"""

import argparse
import datetime as dt
import typing as typ

import lody_session_report_lody as lody_api
import lody_session_report_transcript as transcript_api


def history_details(meta: dict, options: argparse.Namespace) -> dict[str, object]:
    """Read complete visible history to distinguish missing output from placeholders.

    Parameters
    ----------
    meta : dict
        Session metadata naming the session and its workspace.
    options : argparse.Namespace
        Parsed options carrying the CLI path and timeout.

    Returns
    -------
    dict[str, object]
        The session record with its history evidence attached.
    """
    workspace = meta["workspace"]
    detail = lody_api.cli(
        ["session", "show", meta["id"], "--workspace", workspace], options
    )
    session = typ.cast("dict[str, object]", detail["session"])
    current: dict[str, object] = {**session, "workspace": workspace}
    history = lody_api.cli(
        ["session", "history", meta["id"], "--workspace", workspace, "--all"],
        options,
    )
    entries = _history_entries(history)
    outputs = [entry for entry in entries if _is_visible_output(entry)]
    local = transcript_api.native_history(current, full=not outputs)
    current.update(_history_evidence(entries, outputs, local, current))
    return current


def _history_entries(history: dict) -> list[dict]:
    """Return a validated history entry list.

    Parameters
    ----------
    history : dict
        Decoded history response.

    Returns
    -------
    list[dict]
        The response's entries.

    Raises
    ------
    LodyCliError
        The response carries no list, or a non-object entry.
    """
    entries = history.get("entries")
    if not isinstance(entries, list):
        message = "Lody history response carries no entries"
        raise lody_api.LodyCliError(message)
    if not all(isinstance(entry, dict) for entry in entries):
        message = "Lody history response carries a malformed entry"
        raise lody_api.LodyCliError(message)
    return typ.cast("list[dict]", entries)


def _history_evidence(
    entries: list[dict],
    outputs: list[dict],
    local: dt.datetime | None,
    current: dict,
) -> dict[str, object]:
    """Build the evidence fields a history read adds to a session record.

    Parameters
    ----------
    entries : list[dict]
        Every history entry returned for the session.
    outputs : list[dict]
        Visible assistant entries.
    local : datetime | None
        Newest local transcript activity, when present.
    current : dict
        Session record the evidence belongs to.

    Returns
    -------
    dict[str, object]
        Availability, delivery, recency and prompt-time evidence.
    """
    return {
        "history_available": True,
        "latest_user_in_history": any(
            _is_delivered(entry, current) for entry in entries
        ),
        "history_present": bool(outputs) or local is not None,
        "last_history": _last_history(outputs, local),
        "prompt_time": _prompt_time(entries, current.get("processingUserMsgId")),
    }


def _last_history(outputs: list[dict], local: dt.datetime | None) -> str | None:
    """Return the newest visible-history timestamp.

    Parameters
    ----------
    outputs : list[dict]
        Visible assistant entries.
    local : datetime | None
        Newest local transcript activity, when present.

    Returns
    -------
    str | None
        The newest timestamp in ISO form, or ``None`` when there is none.
    """
    times: list[dt.datetime] = [
        stamp
        for entry in outputs
        if (stamp := lody_api.timestamp(entry.get("timestamp")))
    ]
    if local is not None:
        times.append(local)
    return max(times).isoformat() if times else None


def _is_visible_output(entry: dict) -> bool:
    """Report whether a history entry is a non-empty assistant message.

    Parameters
    ----------
    entry : dict
        One history entry.

    Returns
    -------
    bool
        Whether the entry is visible assistant output.
    """
    if entry.get("role") != "assistant":
        return False
    text = entry.get("text", "")
    return isinstance(text, str) and bool(text.strip())


def _is_delivered(entry: dict, current: dict) -> bool:
    """Report whether an entry is the session's latest user message.

    Parameters
    ----------
    entry : dict
        One history entry.
    current : dict
        Session record naming the latest user message.

    Returns
    -------
    bool
        Whether the entry is a user message with the latest message id.
    """
    latest = current.get("latestUserMsgId")
    if latest is None:
        return False
    return entry.get("role") == "user" and entry.get("id") == latest


def _prompt_time(entries: list[dict], processing: object) -> str | None:
    """Return the processing prompt's timestamp, when one is in flight.

    Parameters
    ----------
    entries : list[dict]
        History entries for the session.
    processing : object
        The message id currently being processed, when known.

    Returns
    -------
    str | None
        The newest matching user-entry timestamp, or ``None`` when the session
        is not processing a known message.
    """
    if processing is None:
        return None
    times: list[dt.datetime] = [
        stamp
        for entry in entries
        if entry.get("role") == "user"
        and entry.get("id") == processing
        and (stamp := lody_api.timestamp(entry.get("timestamp")))
    ]
    return max(times).isoformat() if times else None
