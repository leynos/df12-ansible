"""Count the inotify watches one user holds, against the user's limit.

The kernel charges every watch to the real UID of the process that created the
inotify instance, and ``fs.inotify.max_user_watches`` caps that total. The
count is the number of ``inotify wd:`` lines across the ``fdinfo`` of every
inotify descriptor in the user's processes. Inotify *instances* and
descriptors are a separate limit that site issue 290 owns; this module neither
reads nor reports them.

The count is a lower bound unless the scan says it is complete: a process
whose descriptors cannot be read, or a scan that reached its bound, is
reported as incomplete rather than as a smaller number. Two processes that
share one inotify descriptor are each counted, so a shared instance makes the
figure an upper bound for that user; the engine holds its own.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

MAX_PROCESSES = 65536
MAX_DESCRIPTORS = 262144
DEADLINE_SECONDS = 10.0
LIMIT_FILE = "sys/fs/inotify/max_user_watches"
_INOTIFY_LINK = "anon_inode:inotify"
_WATCH_PREFIX = "inotify wd:"
_MAX_DIGITS = 18


class Reading(typ.NamedTuple):
    """A user's watch count, the limit it counts against and its completeness."""

    watches: int
    limit: int
    is_complete: bool


class _Scan:
    """The running total and the bounds of one scan."""

    def __init__(self, clock: cabc.Callable[[], float]) -> None:
        """Start an empty scan whose deadline is measured on ``clock``."""
        self.watches = 0
        self.is_complete = True
        self._clock = clock
        self._deadline = clock() + DEADLINE_SECONDS
        self._descriptors = 0

    def is_exhausted(self) -> bool:
        """Report whether a bound has been reached, marking the scan partial.

        Returns
        -------
        bool
            ``True`` when the scan must stop.
        """
        exhausted = (
            self._descriptors >= MAX_DESCRIPTORS or self._clock() > self._deadline
        )
        self.is_complete = self.is_complete and not exhausted
        return exhausted

    def count_descriptor(self) -> None:
        """Note one descriptor examined."""
        self._descriptors += 1


def _watches_in(text: str) -> int:
    """Count the watch lines of one ``fdinfo`` file.

    Returns
    -------
    int
        The number of lines that describe a watch.
    """
    return sum(1 for line in text.splitlines() if line.startswith(_WATCH_PREFIX))


def _descriptor_names(process: pathlib.Path, scan: _Scan) -> list[str]:
    """List one process's descriptor names, marking the scan if it cannot.

    A process that vanishes mid-scan is a race, not a gap; any other failure to
    list its descriptors leaves the count a lower bound.

    Returns
    -------
    list[str]
        The descriptor names, empty when the process cannot be listed.
    """
    try:
        return [entry.name for entry in (process / "fd").iterdir()]
    except (FileNotFoundError, ProcessLookupError):
        return []
    except OSError:
        scan.is_complete = False
        return []


def _scan_descriptor(process: pathlib.Path, name: str, scan: _Scan) -> None:
    """Add one descriptor's watches to ``scan`` when it is an inotify instance."""
    try:
        if str((process / "fd" / name).readlink()) != _INOTIFY_LINK:
            return
        scan.watches += _watches_in(
            (process / "fdinfo" / name).read_text(encoding="ascii")
        )
    except (FileNotFoundError, ProcessLookupError):
        return
    except (OSError, UnicodeDecodeError):
        scan.is_complete = False


def _scan_process(process: pathlib.Path, scan: _Scan) -> None:
    """Add one process's watches to ``scan``, stopping at the scan's bounds."""
    for name in _descriptor_names(process, scan):
        if scan.is_exhausted():
            return
        scan.count_descriptor()
        _scan_descriptor(process, name, scan)


def _owned_processes(proc: pathlib.Path, uid: int) -> tuple[list[pathlib.Path], bool]:
    """List the processes whose owner is ``uid``.

    Returns
    -------
    tuple[list[pathlib.Path], bool]
        The matching ``/proc/<pid>`` directories, and whether the listing was
        within :data:`MAX_PROCESSES`.
    """
    owned: list[pathlib.Path] = []
    for index, entry in enumerate(proc.iterdir()):
        if index >= MAX_PROCESSES:
            return owned, False
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid == uid:
                owned.append(entry)
        except OSError:
            continue
    return owned, True


def read_limit(proc: pathlib.Path) -> int | None:
    """Read ``fs.inotify.max_user_watches``.

    Returns
    -------
    int | None
        The limit, or ``None`` when it cannot be read.
    """
    try:
        text = (proc / LIMIT_FILE).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    ok = text.isascii() and text.isdigit() and len(text) <= _MAX_DIGITS
    return int(text) if ok else None


def read(
    proc: pathlib.Path, uid: int, clock: cabc.Callable[[], float]
) -> Reading | None:
    """Count ``uid``'s inotify watches.

    Parameters
    ----------
    proc : pathlib.Path
        The ``/proc`` mount.
    uid : int
        The real UID the watches are charged to.
    clock : callable
        A monotonic clock, to bound the scan's run time.

    Returns
    -------
    Reading | None
        The count, its limit and its completeness, or ``None`` when ``/proc``
        or the limit cannot be read at all.
    """
    limit = read_limit(proc)
    if limit is None:
        return None
    try:
        processes, is_listed = _owned_processes(proc, uid)
    except OSError:
        return None
    scan = _Scan(clock)
    scan.is_complete = is_listed
    for process in processes:
        _scan_process(process, scan)
    return Reading(scan.watches, limit, scan.is_complete)
