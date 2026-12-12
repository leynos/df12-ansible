"""Reconstruct visible turns for the installed ``lody-session-report``.

The module enumerates retained logs, reads their lifecycle evidence through the
disposable index when it is healthy, and merges the evidence per session. Each
turn keeps its own identity, so a late finish for an old turn cannot override a
newer turn's state.
"""

import dataclasses
import datetime as dt
import sqlite3
import zlib
from pathlib import Path

import lody_session_report_index as index_api
import lody_session_report_lody as lody_api
import lody_session_report_logs as logs_api
import lody_session_report_merge as merge_api


@dataclasses.dataclass(frozen=True, slots=True)
class CacheOptions:
    """Whether the disposable log index is used, and whether it is rebuilt."""

    enabled: bool = True
    rebuild: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class ScanRequest:
    """The retained logs, session ids and cache policy for one scan."""

    paths: list[Path]
    ids: set[str]
    cache: CacheOptions


@dataclasses.dataclass(slots=True)
class _IndexState:
    """The index connection, which a mid-scan failure retires."""

    db: sqlite3.Connection | None


def collect_turns(
    ids: set[str],
    progress: logs_api.Progress,
    warnings: list[str],
    cache: CacheOptions,
) -> dict[str, merge_api.Turn]:
    """Merge cached events chronologically, keeping older finishes older.

    Parameters
    ----------
    ids : set[str]
        Session identifiers in the current inventory.
    progress : logs_api.Progress
        Collector that reports which retained log is being read.
    warnings : list[str]
        Collector for incomplete evidence, appended in place.
    cache : CacheOptions
        Whether the disposable index is used or rebuilt.

    Returns
    -------
    dict[str, Turn]
        The latest visible turn for each session with retained evidence.
    """
    if not ids:
        return {}
    request = ScanRequest(enumerate_logs(), ids, cache)
    events = _read_events(request, progress, warnings)
    return merge_api.merge_turns(events)


def enumerate_logs() -> list[Path]:
    """List the retained Lody logs in name order.

    Returns
    -------
    list[Path]
        Retained current logs and dated archives, ordered by file name.
    """
    directory = Path.home() / ".lody/logs"
    return sorted(
        path for path in directory.glob("*") if logs_api.LOG_NAME.fullmatch(path.name)
    )


def _read_events(
    request: ScanRequest,
    progress: logs_api.Progress,
    warnings: list[str],
) -> list[tuple[dt.datetime, str, str]]:
    """Read every retained log, preferring the index and falling back per file.

    Parameters
    ----------
    request : ScanRequest
        Retained logs, session identifiers and cache policy.
    progress : logs_api.Progress
        Collector that reports which retained log is being read.
    warnings : list[str]
        Collector for incomplete evidence, appended in place.

    Returns
    -------
    list[tuple[datetime, str, str]]
        Timestamp, session id and line for every matching event.
    """
    retained = {str(path) for path in request.paths}
    state = _IndexState(_open_index(request.cache, retained, warnings))
    events: list[tuple[dt.datetime, str, str]] = []
    try:
        for ordinal, path in enumerate(request.paths, 1):
            progress.update(
                f"Checking retained log: {path.name}", ordinal, len(request.paths)
            )
            records = _path_records(path, state, progress, warnings)
            events.extend(_matching_events(records, request.ids))
    finally:
        if state.db is not None:
            state.db.close()
    return events


def _path_records(
    path: Path,
    state: _IndexState,
    progress: logs_api.Progress,
    warnings: list[str],
) -> list[tuple[str, str, str]]:
    """Read one log's records, disclosing a file that cannot be fully read.

    Parameters
    ----------
    path : Path
        Retained log to read.
    state : _IndexState
        The index connection, retired when it fails mid-scan.
    progress : logs_api.Progress
        Collector that reports which retained log is being read.
    warnings : list[str]
        Collector for incomplete evidence, appended in place.

    Returns
    -------
    list[tuple[str, str, str]]
        Timestamp, session id and line for this log, or no readable records.
    """
    try:
        return _records(path, state, progress, warnings)
    except (OSError, EOFError, zlib.error):
        # A damaged gzip archive raises zlib.error, not OSError, from the
        # middle of its deflate stream.
        warnings.append(f"Could not fully read {path.name}")
        return []


def _matching_events(
    records: list[tuple[str, str, str]],
    ids: set[str],
) -> list[tuple[dt.datetime, str, str]]:
    """Convert the records that belong to the current inventory.

    Parameters
    ----------
    records : list[tuple[str, str, str]]
        Indexed timestamp, session id and line.
    ids : set[str]
        Session identifiers in the current inventory.

    Returns
    -------
    list[tuple[datetime, str, str]]
        Sortable events for the requested sessions.
    """
    events = []
    for record in records:
        event = _event(*record)
        if record[1] in ids and event is not None:
            events.append(event)
    return events


def _open_index(
    cache: CacheOptions,
    retained: set[str],
    warnings: list[str],
) -> sqlite3.Connection | None:
    """Open the index and drop sources that are no longer retained.

    Parameters
    ----------
    cache : CacheOptions
        Whether the disposable index is used or rebuilt.
    retained : set[str]
        Absolute paths of the logs still present on disk.
    warnings : list[str]
        Collector for incomplete evidence, appended in place.

    Returns
    -------
    sqlite3.Connection | None
        The pruned index, or ``None`` when it is disabled or unusable.
    """
    if not cache.enabled:
        return None
    db = None
    try:
        db = logs_api.open_log_cache(rebuild=cache.rebuild)
        with db:
            db.executemany(
                "DELETE FROM files WHERE path=?",
                [
                    (key,)
                    for (key,) in db.execute("SELECT path FROM files")
                    if key not in retained
                ],
            )
    except (OSError, sqlite3.Error):
        warnings.append("Log cache unavailable; scanning logs directly")
        if db is not None:
            db.close()
        return None
    return db


def _records(
    path: Path,
    state: _IndexState,
    progress: logs_api.Progress,
    warnings: list[str],
) -> list[tuple[str, str, str]]:
    """Return one log's records, preferring the index when it is available.

    Parameters
    ----------
    path : Path
        Retained log to read.
    state : _IndexState
        The index connection, retired when it fails mid-scan.
    progress : logs_api.Progress
        Collector that reports which retained log is being read.
    warnings : list[str]
        Collector for incomplete evidence, appended in place.

    Returns
    -------
    list[tuple[str, str, str]]
        Timestamp, session id and line for this log.
    """
    if state.db is None:
        return index_api.read_retained_events(path)
    try:
        return index_api.cached_log_events(state.db, path, progress)
    except sqlite3.Error:
        warnings.append("Log cache busy or invalid; scanning remaining logs directly")
        state.db.close()
        state.db = None
        return index_api.read_retained_events(path)


def _event(stamp: str, sid: str, line: str) -> tuple[dt.datetime, str, str] | None:
    """Convert one indexed record into a sortable lifecycle event.

    Parameters
    ----------
    stamp : str
        Indexed timestamp text.
    sid : str
        Session identifier the record names.
    line : str
        The lifecycle line.

    Returns
    -------
    tuple[datetime, str, str] | None
        The parsed event, or ``None`` when its timestamp is unusable.
    """
    parsed = lody_api.timestamp(stamp)
    if parsed is None:
        return None
    return parsed, sid, line
