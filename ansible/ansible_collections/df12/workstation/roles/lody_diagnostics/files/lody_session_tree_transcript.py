"""Date a local transcript's newest activity for ``lody-session-tree``.

The module reads the recent tail of each matching transcript and reports the
newest usable record timestamp. Metadata timestamps are a fallback, and the
render names which evidence supplied the value.
"""

import datetime as dt
import json
import math
from pathlib import Path

TREE_TAIL_BYTES = 1024 * 1024
SECONDS_PER_HOUR = 3600
SECONDS_PER_MINUTE = 60


def last_session_update(meta: dict[str, object]) -> str:
    """Describe when the session last produced visible local activity.

    Parameters
    ----------
    meta : dict[str, object]
        Offline session metadata, including the native transcript identifier.

    Returns
    -------
    str
        An absolute timestamp with its age and evidence source, or ``unknown``.
    """
    latest, seen = _transcript_latest(_tree_transcript_paths(meta))
    source = _transcript_source(meta)
    if latest is None:
        latest = _metadata_timestamp(meta.get("lastMessageAt"))
        source = _fallback_source(transcript_seen=seen)
    if latest is None:
        return "unknown"
    return _age_detail(latest, source)


def _tree_transcript_paths(meta: dict[str, object]) -> list[Path]:
    """List the local transcript files that can hold this session's activity.

    Parameters
    ----------
    meta : dict[str, object]
        Offline session metadata naming the agent type and transcript id.

    Returns
    -------
    list[Path]
        Existing transcript candidates, including Claude subagent files.
    """
    native_id = meta.get("acpSessionId", "")
    if not isinstance(native_id, str) or not native_id:
        return []
    home = Path.home()
    if meta.get("agentType") == "codex":
        return list((home / ".codex/sessions").glob(f"*/*/*/*{native_id}.jsonl"))
    if meta.get("agentType") != "claude":
        return []
    paths = list((home / ".claude/projects").glob(f"*/{native_id}.jsonl"))
    for path in paths.copy():
        paths.extend((path.parent / native_id / "subagents").glob("*.jsonl"))
    return paths


def _transcript_latest(
    paths: list[Path],
) -> tuple[dt.datetime | None, bool]:
    """Find the newest usable timestamp across the transcript tails.

    Parameters
    ----------
    paths : list[Path]
        Transcript candidates to inspect.

    Returns
    -------
    tuple[datetime | None, bool]
        The newest timestamp and whether any transcript could be read.
    """
    latest: dt.datetime | None = None
    readable = False
    for path in paths:
        stamp, opened = _tail_timestamp(path)
        readable = readable or opened
        if _is_newer_transcript(stamp, latest):
            latest = stamp
    return latest, readable


def _is_newer_transcript(stamp: dt.datetime | None, latest: dt.datetime | None) -> bool:
    """Report whether a candidate timestamp supersedes the newest so far.

    Parameters
    ----------
    stamp : datetime | None
        Candidate record timestamp, absent when the record had none.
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


def _tail_timestamp(path: Path) -> tuple[dt.datetime | None, bool]:
    """Read one transcript's recent tail and return its newest timestamp.

    Parameters
    ----------
    path : Path
        Transcript file to read.

    Returns
    -------
    tuple[datetime | None, bool]
        The newest usable record timestamp and whether the file was readable.
    """
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - TREE_TAIL_BYTES))
            lines = stream.read().decode(errors="replace").splitlines()
    except OSError:
        return None, False
    for line in reversed(lines):
        stamp = _record_timestamp(line)
        if stamp is not None:
            return stamp, True
    return None, True


def _record_timestamp(line: str) -> dt.datetime | None:
    """Read one transcript record's timestamp, ignoring malformed records.

    Parameters
    ----------
    line : str
        One JSONL record from an agent transcript.

    Returns
    -------
    datetime | None
        The record timestamp in UTC, or ``None`` when it is unusable.
    """
    try:
        record = json.loads(line)
        value = record["timestamp"]
        if not isinstance(value, str):
            return None
        stamp = dt.datetime.fromisoformat(value)
    except (ValueError, KeyError, TypeError):
        return None
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=dt.UTC)
    return stamp


def _metadata_timestamp(value: object) -> dt.datetime | None:
    """Convert a Lody millisecond epoch into a UTC timestamp.

    Parameters
    ----------
    value : object
        ``lastMessageAt`` metadata, which may be absent or malformed.

    Returns
    -------
    datetime | None
        The converted timestamp, or ``None`` when it is unusable.
    """
    if not isinstance(value, (float, int)) or not math.isfinite(value):
        return None
    try:
        return dt.datetime.fromtimestamp(value / 1000, dt.UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _transcript_source(meta: dict[str, object]) -> str:
    """Name the transcript evidence that a matching agent type writes.

    Parameters
    ----------
    meta : dict[str, object]
        Offline session metadata naming the agent type.

    Returns
    -------
    str
        The evidence description used in the rendered age.
    """
    if meta.get("agentType") == "claude":
        return "local agent transcript, including subagents"
    return "local agent transcript"


def _fallback_source(*, transcript_seen: bool) -> str:
    """Name why metadata supplied the timestamp instead of a transcript.

    Parameters
    ----------
    transcript_seen : bool
        Whether at least one transcript file could be opened.

    Returns
    -------
    str
        The evidence description used in the rendered age.
    """
    if transcript_seen:
        return "Lody message metadata; no timestamp in the recent transcript tail"
    return "Lody message metadata; local transcript unavailable"


def _age_detail(latest: dt.datetime, source: str) -> str:
    """Render a timestamp with its age and the evidence that supplied it.

    Parameters
    ----------
    latest : datetime
        Newest observed activity timestamp.
    source : str
        Description of the evidence that supplied the timestamp.

    Returns
    -------
    str
        The local timestamp, its elapsed age, and the evidence description.
    """
    age = max(0, int((dt.datetime.now(dt.UTC) - latest).total_seconds()))
    hours, remainder = divmod(age, SECONDS_PER_HOUR)
    minutes, seconds = divmod(remainder, SECONDS_PER_MINUTE)
    elapsed = f"{hours}h {minutes}m {seconds}s" if hours else f"{minutes}m {seconds}s"
    return (
        f"{latest.astimezone().isoformat(timespec='seconds')} ({elapsed} ago; {source})"
    )
