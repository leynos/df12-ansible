"""Index and read Lody logs for the installed ``lody-session-report``.

The disposable SQLite index lives in the private XDG cache and records file
identity, size, modification time, complete-line offset and a small checksum.
Plain append-only logs resume at the saved offset; changed archives and
rewritten files are reindexed. A damaged or contended index falls back to a
direct scan rather than hiding evidence.
"""

import gzip
import hashlib
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import typing as typ
from pathlib import Path

import lody_session_report_lody as lody_api

CACHE_VERSION = 1
LOG_MARKERS = (
    "name=execution.visible_turn ",
    "name=agent_prompt status=error ",
    "Session initialization stalled at ",
)
LOG_NAME = re.compile(r"\d{4}-\d{2}-\d{2}\.log(?:\.\d+)?(?:\.gz)?$")
SESSION_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SESSION = re.compile(rf"sessionId=({SESSION_UUID})|\[({SESSION_UUID})\]")
CHECKPOINT_BYTES = 4096


class Progress:
    """Animate stderr while even a slow CLI call is still collecting."""

    def __init__(self) -> None:
        """Start the spinner state without a running thread."""
        self.message = "Starting collection"
        self.started = time.monotonic()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.animate, daemon=True)

    def update(self, label: str, done: int = 0, total: int = 0) -> None:
        """Record the current label and render a bounded progress bar.

        Parameters
        ----------
        label : str
            Description of the work now in progress.
        done : int
            Completed items, shown beside the bar.
        total : int
            Total items, which suppresses the bar when it is zero.
        """
        bar = ""
        if total:
            filled = int(20 * done / total)
            empty = 20 - filled
            bar = f" [{'━' * filled}{'─' * empty}] {done}/{total}"
        self.message = label + bar
        if not sys.stderr.isatty():
            print(self.message, file=sys.stderr, flush=True)

    def animate(self) -> None:
        """Repaint a spinner line while the collection thread is alive."""
        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        counter = 0
        while not self.stop.wait(0.1):
            if sys.stderr.isatty():
                width = shutil.get_terminal_size((100, 24)).columns
                elapsed = time.monotonic() - self.started
                frame = frames[counter % len(frames)]
                text = f"{frame} {elapsed:.0f}s · {self.message}"
                print(
                    "\r\033[2K" + text[: max(10, width - 1)],
                    end="",
                    file=sys.stderr,
                    flush=True,
                )
            counter += 1

    def __enter__(self) -> typ.Self:
        """Start the animation thread and return this collector.

        Returns
        -------
        Progress
            This collector, with a running animation thread.
        """
        self.thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        """Stop the animation thread and clear its rendered line."""
        self.stop.set()
        self.thread.join()
        if sys.stderr.isatty():
            print("\r\033[2K", end="", file=sys.stderr, flush=True)


def log_cache_path() -> Path:
    """Use the absolute XDG cache location, otherwise the standard home fallback.

    Returns
    -------
    Path
        The disposable SQLite index path for the retained log scan.
    """
    configured = os.environ.get("XDG_CACHE_HOME", "")
    override = Path(configured)
    base = override if override.is_absolute() else Path.home() / ".cache"
    return base / "lody-session-report" / "logs.sqlite3"


def open_log_cache(*, rebuild: bool) -> sqlite3.Connection:
    """Open a private, disposable index with bounded lock waits and WAL readers.

    Parameters
    ----------
    rebuild : bool
        Whether to drop the indexed events and files before reuse.

    Returns
    -------
    sqlite3.Connection
        An initialised connection whose schema matches ``CACHE_VERSION``.

    Raises
    ------
    sqlite3.Error
        The index cannot be opened, initialised, or migrated.
    """
    path = log_cache_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(path, timeout=0.25)
    try:
        _initialise_cache(db, rebuild=rebuild)
    except sqlite3.Error:
        db.close()
        raise
    return db


def _initialise_cache(db: sqlite3.Connection, *, rebuild: bool) -> None:
    """Create or migrate the index schema for one cache version.

    Parameters
    ----------
    db : sqlite3.Connection
        Connection to initialise.
    rebuild : bool
        Whether to drop indexed events and files first.
    """
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    with db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if rebuild or version != CACHE_VERSION:
            db.execute("DROP TABLE IF EXISTS events")
            db.execute("DROP TABLE IF EXISTS files")
        db.execute(
            "CREATE TABLE IF NOT EXISTS files ("
            "path TEXT PRIMARY KEY, device INTEGER, inode INTEGER, size INTEGER, "
            "mtime INTEGER, offset INTEGER, checkpoint TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS events ("
            "path TEXT REFERENCES files(path) ON DELETE CASCADE, offset INTEGER, "
            "stamp TEXT, session TEXT, line TEXT, PRIMARY KEY(path, offset))"
        )
        db.execute("CREATE INDEX IF NOT EXISTS events_session ON events(session)")
        db.execute(f"PRAGMA user_version={CACHE_VERSION}")


def log_checkpoint(path: Path, offset: int) -> str:
    """Check the old prefix and offset boundary before trusting append-only growth.

    Parameters
    ----------
    path : Path
        Log file whose indexed prefix is verified.
    offset : int
        Byte offset the index has already consumed.

    Returns
    -------
    str
        A digest over the first and last retained chunks of the prefix.
    """
    with path.open("rb") as stream:
        prefix = stream.read(min(offset, CHECKPOINT_BYTES))
        stream.seek(max(0, offset - CHECKPOINT_BYTES))
        tail = stream.read(min(offset, CHECKPOINT_BYTES))
    return hashlib.sha256(prefix + tail).hexdigest()


def read_log_events(
    path: Path,
    snapshot: os.stat_result,
    offset: int = 0,
) -> tuple[list[tuple[int, str, str, str]], int]:
    """Read complete lifecycle and error lines from one retained log.

    Parameters
    ----------
    path : Path
        Log or archive to read.
    snapshot : os.stat_result
        Identity and size taken before the read.
    offset : int
        Byte offset already indexed, which a plain log resumes from.

    Returns
    -------
    tuple[list[tuple[int, str, str, str]], int]
        Complete matching records and the offset consumed by this read.
    """
    compressed = path.suffix == ".gz"
    events = []
    with _open_log(path, compressed=compressed) as stream:
        if not compressed:
            _require_same_file(stream, snapshot)
        stream.seek(offset)
        while compressed or stream.tell() < snapshot.st_size:
            position = stream.tell()
            raw = stream.readline()
            if not raw:
                break
            if _incomplete_line(stream, raw, snapshot, compressed=compressed):
                stream.seek(position)
                break
            record = _log_record(position, raw)
            if record is not None:
                events.append(record)
        return events, stream.tell()


def _open_log(path: Path, *, compressed: bool) -> typ.BinaryIO:
    """Open a log for binary reading, decompressing an archive transparently.

    Parameters
    ----------
    path : Path
        Log or archive to open.
    compressed : bool
        Whether the file is a gzip archive.

    Returns
    -------
    BinaryIO
        A binary stream positioned at the start of the log.
    """
    if compressed:
        return typ.cast("typ.BinaryIO", gzip.open(path, "rb"))
    return path.open("rb")


def _require_same_file(stream: typ.BinaryIO, snapshot: os.stat_result) -> None:
    """Reject a plain log that was replaced between the snapshot and the open.

    Parameters
    ----------
    stream : BinaryIO
        Open log stream.
    snapshot : os.stat_result
        Identity recorded before the read.

    Raises
    ------
    OSError
        The open file is a different device or inode.
    """
    opened = os.fstat(stream.fileno())
    if (opened.st_dev, opened.st_ino) != (snapshot.st_dev, snapshot.st_ino):
        message = "Log was replaced while opening"
        raise OSError(message)


def _incomplete_line(
    stream: typ.BinaryIO,
    raw: bytes,
    snapshot: os.stat_result,
    *,
    compressed: bool,
) -> bool:
    """Report whether this line is unfinished or past the snapshotted size.

    Parameters
    ----------
    stream : BinaryIO
        Open log stream, read past the line.
    raw : bytes
        The line just read.
    snapshot : os.stat_result
        Identity and size taken before the read.
    compressed : bool
        Whether the stream decompresses an archive.

    Returns
    -------
    bool
        Whether the reader must stop before consuming the line.
    """
    if not raw.endswith(b"\n"):
        return True
    return not compressed and stream.tell() > snapshot.st_size


def _log_record(position: int, raw: bytes) -> tuple[int, str, str, str] | None:
    """Parse one complete line into an indexed event, ignoring other output.

    Parameters
    ----------
    position : int
        Stream offset the line starts at.
    raw : bytes
        Complete line, including its newline.

    Returns
    -------
    tuple[int, str, str, str] | None
        The offset, timestamp, session id and line, or no lifecycle evidence.
    """
    line = raw.decode("utf-8", errors="replace")
    if not any(marker in line for marker in LOG_MARKERS):
        return None
    match = SESSION.search(line)
    stamp = lody_api.timestamp(line.split(" ", 1)[0])
    if match and stamp is not None:
        sid = next(part for part in match.groups() if part)
        return position, stamp.isoformat(), sid, line
    return None
