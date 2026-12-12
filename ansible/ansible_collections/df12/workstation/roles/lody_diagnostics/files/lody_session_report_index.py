"""Maintain the disposable SQLite log index for ``lody-session-report``.

The index records each retained log's identity, size, modification time,
complete-line offset and a small prefix/boundary checksum. A plain log that
only grew resumes at the saved offset; changed archives and rewritten files
are reindexed, and an entry whose source file disappears is dropped so the
report keeps its retained-log evidence policy.
"""

import dataclasses
import os
import sqlite3
from pathlib import Path

import lody_session_report_logs as logs_api


@dataclasses.dataclass(frozen=True, slots=True)
class FileState:
    """Snapshot identity and the index row recorded for one retained log."""

    snapshot: os.stat_result
    fingerprint: tuple[int, int, int, int]
    row: tuple | None


def cached_log_events(
    db: sqlite3.Connection,
    path: Path,
    progress: logs_api.Progress,
) -> list[tuple[str, str, str]]:
    """Reuse an immutable log, or transactionally index appended records.

    Parameters
    ----------
    db : sqlite3.Connection
        The private index connection.
    path : Path
        Log or archive to read through the index.
    progress : logs_api.Progress
        Collector that reports which file is being read.

    Returns
    -------
    list[tuple[str, str, str]]
        Indexed timestamp, session id and line for this file.
    """
    snapshot = path.stat()
    key = str(path)
    fingerprint = (
        snapshot.st_dev,
        snapshot.st_ino,
        snapshot.st_size,
        snapshot.st_mtime_ns,
    )
    row = db.execute(
        "SELECT device,inode,size,mtime,offset,checkpoint FROM files WHERE path=?",
        (key,),
    ).fetchone()
    state = FileState(snapshot, fingerprint, row)
    if row and tuple(row[:4]) == fingerprint:
        progress.update(f"Using cached log: {path.name}")
    else:
        _index_log(db, path, state, progress)
    return _indexed_events(db, key, fingerprint)


def _index_log(
    db: sqlite3.Connection,
    path: Path,
    state: FileState,
    progress: logs_api.Progress,
) -> None:
    """Index a changed log, transactionally replacing or extending its records.

    Parameters
    ----------
    db : sqlite3.Connection
        The private index connection.
    path : Path
        Log or archive to index.
    state : FileState
        Snapshot identity and the index row recorded for this file.
    progress : logs_api.Progress
        Collector that reports which file is being indexed.

    Raises
    ------
    sqlite3.OperationalError
        The index advanced concurrently and this write must be retried.
    """
    key = str(path)
    append = _is_append_only(path, state)
    offset = state.row[4] if append and state.row is not None else 0
    action = "Reading appended data" if append else "Indexing log"
    progress.update(f"{action}: {path.name}")
    records, end = logs_api.read_log_events(path, state.snapshot, offset)
    _require_unchanged(path, state)
    checkpoint = "" if path.suffix == ".gz" else logs_api.log_checkpoint(path, end)
    _require_unchanged(path, state)
    # Parsing happens outside the write transaction so a cold gzip scan cannot
    # hold the writer lock for minutes on a busy multi-agent host.
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            "SELECT device,inode,size,mtime,offset,checkpoint FROM files WHERE path=?",
            (key,),
        ).fetchone()
        if current != state.row:
            message = "Log cache advanced concurrently"
            raise sqlite3.OperationalError(message)
        if not append:
            db.execute("DELETE FROM files WHERE path=?", (key,))
        db.execute(
            "INSERT INTO files VALUES (?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET "
            "device=excluded.device,inode=excluded.inode,size=excluded.size,"
            "mtime=excluded.mtime,offset=excluded.offset,checkpoint=excluded.checkpoint",
            (key, *state.fingerprint, end, checkpoint),
        )
        db.executemany(
            "INSERT OR REPLACE INTO events VALUES (?,?,?,?,?)",
            [(key, *record) for record in records],
        )


def _require_unchanged(path: Path, state: FileState) -> None:
    """Reject a log rewritten between the snapshot and the checkpoint.

    Parameters
    ----------
    path : Path
        Log or archive that was just read.
    state : FileState
        Snapshot identity taken before the read.

    Raises
    ------
    sqlite3.OperationalError
        The file changed while it was being indexed, so the events and the
        checkpoint would describe different versions.
    """
    current = path.stat()
    fingerprint = (
        current.st_dev,
        current.st_ino,
        current.st_size,
        current.st_mtime_ns,
    )
    if fingerprint != state.fingerprint:
        message = "Log changed while it was being indexed"
        raise sqlite3.OperationalError(message)


def _is_append_only(path: Path, state: FileState) -> bool:
    """Report whether indexed evidence can be extended instead of rebuilt.

    Parameters
    ----------
    path : Path
        Log or archive being indexed.
    state : FileState
        Snapshot identity and the index row recorded for this file.

    Returns
    -------
    bool
        Whether the file is the same non-compressed log, only longer, and its
        indexed prefix still hashes to the stored checkpoint.
    """
    row = state.row
    if row is None:
        return False
    if path.suffix == ".gz" or tuple(row[:2]) != state.fingerprint[:2]:
        return False
    if state.snapshot.st_size <= row[2] or state.snapshot.st_mtime_ns < row[3]:
        return False
    return logs_api.log_checkpoint(path, row[4]) == row[5]


def _indexed_events(
    db: sqlite3.Connection,
    key: str,
    fingerprint: tuple[int, int, int, int],
) -> list[tuple[str, str, str]]:
    """Read one file's indexed events after confirming its identity.

    Parameters
    ----------
    db : sqlite3.Connection
        The private index connection.
    key : str
        Absolute log path used as the index key.
    fingerprint : tuple[int, int, int, int]
        Device, inode, size and modification time expected in the index.

    Returns
    -------
    list[tuple[str, str, str]]
        Indexed timestamp, session id and line for this file.

    Raises
    ------
    sqlite3.OperationalError
        The index changed concurrently and this read must be retried.
    """
    with db:
        db.execute("BEGIN")
        current = db.execute(
            "SELECT device,inode,size,mtime FROM files WHERE path=?", (key,)
        ).fetchone()
        if current != fingerprint:
            message = "Log cache changed concurrently"
            raise sqlite3.OperationalError(message)
        return db.execute(
            "SELECT stamp,session,line FROM events WHERE path=?", (key,)
        ).fetchall()


def read_retained_events(path: Path) -> list[tuple[str, str, str]]:
    """Read one log directly, without the disposable index.

    Parameters
    ----------
    path : Path
        Log or archive to read.

    Returns
    -------
    list[tuple[str, str, str]]
        Complete matching timestamp, session id and line records.
    """
    parsed, _ = logs_api.read_log_events(path, path.stat())
    return [(stamp, sid, line) for _, stamp, sid, line in parsed]
