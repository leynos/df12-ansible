"""Read local agent transcripts for the installed ``lody-session-report``.

The module finds visible agent output or tool activity in the newest part of a
transcript, excluding metadata records and heartbeats. A missing or unreadable
transcript supplies no timestamp rather than a guess.
"""

import datetime as dt
import json
import re
from pathlib import Path

import lody_session_report_lody as lody_api

CODEX_ACTIVITY = frozenset({
    "message",
    "function_call",
    "function_call_output",
    "custom_tool_call",
    "custom_tool_call_output",
    "agent_message",
})
SESSION_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
HISTORY_TAIL_BYTES = 1024 * 1024


def message_content(record: dict) -> list[object]:
    """Return a transcript record's content blocks, ignoring malformed shapes.

    Parameters
    ----------
    record : dict
        One decoded transcript record.

    Returns
    -------
    list[object]
        The record's content blocks, or an empty list when it carries none.
    """
    message = record.get("message")
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    return content if isinstance(content, list) else []


def native_history(meta: dict, *, full: bool = False) -> dt.datetime | None:
    """Read recent agent output or tool activity, excluding bookkeeping.

    Parameters
    ----------
    meta : dict
        Session metadata naming the agent type and native transcript id.
    full : bool
        Whether to scan the whole transcript instead of its recent tail.

    Returns
    -------
    datetime | None
        The newest meaningful activity timestamp, or ``None`` when absent.
    """
    native = meta.get("acpSessionId")
    if not native or not re.fullmatch(SESSION_UUID, native):
        return None
    latest: dt.datetime | None = None
    for path in _history_transcript_paths(meta, native):
        stamp = _newest_activity(path, meta, full=full)
        if _is_newer_activity(stamp, latest):
            latest = stamp
    return latest


def _is_newer_activity(
    stamp: dt.datetime | None,
    latest: dt.datetime | None,
) -> bool:
    """Report whether a candidate timestamp supersedes the newest so far.

    Parameters
    ----------
    stamp : datetime | None
        Candidate activity timestamp, absent when the transcript had none.
    latest : datetime | None
        Newest timestamp collected so far.

    Returns
    -------
    bool
        Whether the candidate is present and later than the current newest.
    """
    if stamp is None:
        return False
    return latest is None or stamp > latest


def _history_transcript_paths(meta: dict, native: str) -> list[Path]:
    """List the transcript files that can hold this session's activity.

    Parameters
    ----------
    meta : dict
        Session metadata naming the agent type.
    native : str
        Native transcript identifier.

    Returns
    -------
    list[Path]
        Existing transcript candidates, including Claude subagent files.
    """
    home = Path.home()
    if meta.get("agentType") == "codex":
        return list((home / ".codex/sessions").glob(f"*/*/*/*{native}.jsonl"))
    paths = list((home / ".claude/projects").glob(f"*/{native}.jsonl"))
    for path in paths.copy():
        paths.extend((path.parent / native / "subagents").glob("*.jsonl"))
    return paths


def _newest_activity(
    path: Path,
    meta: dict,
    *,
    full: bool,
) -> dt.datetime | None:
    """Read one transcript's newest activity, from its tail unless ``full``.

    Parameters
    ----------
    path : Path
        Transcript file to read.
    meta : dict
        Session metadata holding the session's creation time.
    full : bool
        Whether to scan the whole file rather than its recent tail.

    Returns
    -------
    datetime | None
        The newest meaningful timestamp, or ``None`` when none is present.
    """
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            stream.seek(0 if full else max(0, stream.tell() - HISTORY_TAIL_BYTES))
            lines = stream.read().splitlines()
    except OSError:
        return None
    created = lody_api.timestamp(meta.get("createdAt"))
    for line in reversed(lines):
        stamp = _activity_stamp(line, created)
        if stamp is not None:
            return stamp
    return None


def _activity_stamp(
    line: bytes,
    created: dt.datetime | None,
) -> dt.datetime | None:
    """Read one transcript line's meaningful activity timestamp.

    Parameters
    ----------
    line : bytes
        One JSONL record from an agent transcript.
    created : datetime | None
        Session creation timestamp, used to discard pre-session records.

    Returns
    -------
    datetime | None
        The record timestamp, or ``None`` when the line is not evidence.
    """
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or not _meaningful(record):
        return None
    stamp = lody_api.timestamp(record.get("timestamp"))
    if stamp is None:
        return None
    if created is not None and stamp < created:
        return None
    return stamp


def _meaningful(record: dict) -> bool:
    """Report whether a record shows visible agent output or tool activity.

    Parameters
    ----------
    record : dict
        One decoded transcript record.

    Returns
    -------
    bool
        Whether the record is assistant output, a tool result, or codex
        activity rather than metadata or a heartbeat.
    """
    kind = record.get("type")
    payload = record.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    if kind == "assistant":
        return True
    if kind == "user":
        return _has_tool_result(record)
    return kind == "response_item" and _codex_activity(payload)


def _has_tool_result(record: dict) -> bool:
    """Report whether a user record carries a tool result.

    Parameters
    ----------
    record : dict
        One decoded transcript record.

    Returns
    -------
    bool
        Whether any content block is a tool result.
    """
    return any(
        isinstance(block, dict) and block.get("type") == "tool_result"
        for block in message_content(record)
    )


def _codex_activity(payload: dict) -> bool:
    """Report whether a codex payload is visible activity rather than metadata.

    Parameters
    ----------
    payload : dict
        The record's payload section.

    Returns
    -------
    bool
        Whether the payload type is activity, requiring assistant role for a
        plain message.
    """
    payload_type = payload.get("type")
    if not isinstance(payload_type, str) or payload_type not in CODEX_ACTIVITY:
        return False
    return payload_type != "message" or payload.get("role") == "assistant"
