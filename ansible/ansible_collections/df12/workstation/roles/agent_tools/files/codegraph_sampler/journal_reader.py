"""Read a bounded batch of journal entries after a persisted cursor.

``journalctl`` is the only reader: it applies journald's own access control and
returns each entry's trusted fields (``_UID``, ``_SYSTEMD_UNIT``) beside the
authored ones. One run reads at most :data:`MAX_ENTRIES` entries and
:data:`MAX_BYTES` bytes within :data:`DEADLINE_SECONDS`, then stops and reports
a backlog, so a flood of forged records costs the sampler a bounded amount of
work and the cursor still advances.
"""

from __future__ import annotations

import json
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tool and argv vector only.
import threading
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

MAX_ENTRIES = 2000
MAX_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 65536
DEADLINE_SECONDS = 20.0
WAIT_SECONDS = 5.0
_CURSOR_PREFIX = re.compile(rb'\{\s*"__CURSOR"\s*:\s*"([^"\\]{1,512})"')


class Batch(typ.NamedTuple):
    """One read of the journal.

    ``is_available`` is ``False`` when ``journalctl`` could not run or failed,
    in which case ``entries`` is empty and the cursor must not move.
    ``has_backlog`` means the read stopped at a bound with entries remaining.
    ``malformed`` counts lines that were not JSON objects or were oversized.
    """

    entries: list[dict[str, object]]
    cursor: str | None
    is_available: bool
    has_backlog: bool
    malformed: int


UNAVAILABLE = Batch([], None, is_available=False, has_backlog=False, malformed=0)


class Process(typ.Protocol):
    """The slice of ``subprocess.Popen`` the reader uses."""

    stdout: typ.IO[bytes] | None

    def kill(self) -> None:
        """Stop the process now."""

    def wait(self, timeout: float | None = None) -> int:
        """Wait for exit and return the status."""


class Opener(typ.Protocol):
    """Starts ``journalctl``; injectable so the reader is testable."""

    def __call__(self, argv: list[str]) -> Process:
        """Start one process with a piped standard output."""


def start_journalctl(argv: list[str]) -> Process:
    """Start ``journalctl`` without a shell and with standard error discarded.

    Returns
    -------
    Process
        The running process.
    """
    return subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - explicit argv, never a shell.
        argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )


def build_argv(
    cursor: str | None, engine_unit: str, message_ids: cabc.Iterable[str]
) -> list[str]:
    """Build the query for our records and systemd's records for the engine.

    ``+`` is journalctl's OR: the first match is every CodeGraph telemetry
    record, the second is systemd's own (PID 1) job records about the engine
    unit, narrowed to the message IDs the sampler counts so that routine
    "Starting" and "Consumed" lines are never read.

    Returns
    -------
    list[str]
        The argument vector.
    """
    after = ["--after-cursor", cursor] if cursor else []
    return [
        "journalctl",
        "--output=json",
        "--no-pager",
        "--quiet",
        *after,
        "CODEGRAPH_SCHEMA=1",
        "+",
        "_PID=1",
        f"UNIT={engine_unit}",
        *(f"MESSAGE_ID={message_id}" for message_id in sorted(message_ids)),
    ]


def _decode(line: bytes) -> dict[str, object] | None:
    """Parse one line as a JSON object.

    Returns
    -------
    dict[str, object] | None
        The entry, or ``None`` if the line is not a JSON object.
    """
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return entry if isinstance(entry, dict) else None


class _Read(typ.NamedTuple):
    """What one pass over the output produced.

    ``cursor`` is the cursor of the last line that carried one, decoded or
    discarded, so the run can resume past oversized entries too.
    """

    entries: list[dict[str, object]]
    malformed: int
    cursor: str | None
    is_cut: bool


def _oversized_cursor(first_chunk: bytes) -> str | None:
    """Recover the cursor of an oversized entry from its first chunk.

    ``journalctl`` writes ``__CURSOR`` first, and only ``journald`` may set a
    field that starts with an underscore, so a match anchored at the start of
    the line cannot be forged by the entry's own data.

    Returns
    -------
    str | None
        The cursor text, or ``None`` if the line does not start with one.
    """
    match = _CURSOR_PREFIX.match(first_chunk)
    return match.group(1).decode("ascii") if match else None


def _drain_line(stream: typ.IO[bytes], budget: int) -> int:
    """Discard the rest of an oversized line, reading at most ``budget`` bytes.

    Returns
    -------
    int
        The number of bytes consumed, so the caller can charge them.
    """
    consumed = 0
    while consumed < budget:
        chunk = stream.readline(MAX_LINE_BYTES)
        consumed += len(chunk)
        if not chunk or chunk.endswith(b"\n"):
            break
    return consumed


def _read_entries(stream: typ.IO[bytes]) -> _Read:
    """Read entries until end of stream or a bound.

    Returns
    -------
    _Read
        The entries, the malformed-line count, the cursor to resume after and
        whether a bound was hit before the stream ended.
    """
    entries: list[dict[str, object]] = []
    malformed = 0
    total = 0
    cursor: str | None = None
    while len(entries) + malformed < MAX_ENTRIES and total < MAX_BYTES:
        line = stream.readline(MAX_LINE_BYTES)
        if not line:
            return _Read(entries, malformed, cursor, is_cut=False)
        total += len(line)
        if not line.endswith(b"\n") and len(line) == MAX_LINE_BYTES:
            cursor = _oversized_cursor(line) or cursor
            total += _drain_line(stream, MAX_BYTES - total)
            malformed += 1
            continue
        entry = _decode(line)
        if entry is None:
            malformed += 1
            continue
        entries.append(entry)
        entry_cursor = entry.get("__CURSOR")
        cursor = entry_cursor if isinstance(entry_cursor, str) else cursor
    return _Read(entries, malformed, cursor, is_cut=True)


class _Finished(typ.NamedTuple):
    """A read that ran to its end, and how its process ended."""

    read: _Read
    status: int
    is_deadline_kill: bool


def _run_with_deadline(process: Process, stdout: typ.IO[bytes]) -> _Finished | None:
    """Read ``process`` under a watchdog that kills it at the deadline.

    Returns
    -------
    _Finished | None
        The read and the process status, or ``None`` if the process could not
        be read or reaped.
    """
    timed_out = threading.Event()

    def expire() -> None:
        """Stop a read that has outlived its deadline, and remember why."""
        timed_out.set()
        process.kill()

    watchdog = threading.Timer(DEADLINE_SECONDS, expire)
    watchdog.start()
    try:
        read = _read_entries(stdout)
        if read.is_cut:
            process.kill()
        status = process.wait(WAIT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        return None
    finally:
        watchdog.cancel()
        stdout.close()
    return _Finished(read, status, timed_out.is_set())


def _classify(finished: _Finished) -> Batch:
    """Turn a finished read into a batch, or report the journal unavailable.

    A deadline kill ends the stream like a clean exit but with a signalled
    status. What was read before it is still sound, so keep it and report a
    backlog; otherwise a window too slow to finish would pin the cursor.

    Returns
    -------
    Batch
        The batch, unavailable only for a failed read that made no progress.
    """
    read = finished.read
    has_progress = bool(read.entries) or read.cursor is not None
    is_deadline_cut = (
        finished.is_deadline_kill and finished.status != 0 and has_progress
    )
    is_cut = read.is_cut or is_deadline_cut
    if not is_cut and finished.status != 0:
        return UNAVAILABLE
    return Batch(
        read.entries,
        read.cursor,
        is_available=True,
        has_backlog=is_cut,
        malformed=read.malformed,
    )


def read_batch(
    cursor: str | None,
    engine_unit: str,
    message_ids: cabc.Iterable[str],
    opener: Opener,
) -> Batch:
    """Read the next bounded batch of entries.

    Parameters
    ----------
    cursor : str | None
        The cursor of the last entry already processed, if any.
    engine_unit : str
        The engine unit whose systemd records are wanted.
    message_ids : iterable[str]
        The systemd message IDs to select.
    opener : Opener
        Starts the process; :func:`start_journalctl` in production.

    Returns
    -------
    Batch
        The entries and the cursor to persist. Unavailable when the process
        cannot start or exits non-zero without having produced anything. A
        read cut by a bound or by the deadline after producing entries is a
        partial batch that reports a backlog.
    """
    try:
        process = opener(build_argv(cursor, engine_unit, message_ids))
    except OSError:
        return UNAVAILABLE
    if process.stdout is None:
        process.kill()
        return UNAVAILABLE
    finished = _run_with_deadline(process, process.stdout)
    return UNAVAILABLE if finished is None else _classify(finished)
