"""Parse the procfs entries the fixture's identity checks depend on.

Both readers take the procfs root as an argument so tests can point them at a
temporary tree holding the awkward shapes a live kernel produces.
"""

from __future__ import annotations

import pathlib

PROC_ROOT = pathlib.Path("/proc")
START_TICKS_FIELD = 19  # Field 22 of stat, counted after the command name.


def process_start_ticks(pid: int, proc_root: pathlib.Path = PROC_ROOT) -> int | None:
    """Read a process's start time in clock ticks since boot.

    Parameters
    ----------
    pid
        Process ID to inspect.
    proc_root
        Procfs mount to read.

    Returns
    -------
    int or None
        Field 22 of ``<proc_root>/<pid>/stat``, or ``None`` when the process
        has gone. Any other read failure propagates as :class:`OSError` so
        callers can tell "gone" from "unreadable"; a malformed line raises
        :class:`ValueError` or :class:`IndexError`.
    """
    try:
        stat = (proc_root / str(pid) / "stat").read_text(encoding="ascii")
    except (FileNotFoundError, ProcessLookupError):
        return None
    # The command name is parenthesised and may itself hold spaces or ")", so
    # fields are counted from the last ")" rather than split from the start.
    fields = stat[stat.rindex(")") + 2 :].split()
    return int(fields[START_TICKS_FIELD])


def engine_uids(pid: int, proc_root: pathlib.Path = PROC_ROOT) -> frozenset[str]:
    """Return the real, effective, saved and filesystem UIDs of a process.

    Parameters
    ----------
    pid
        Process ID to inspect.
    proc_root
        Procfs mount to read.

    Returns
    -------
    frozenset[str]
        The distinct UIDs from ``<proc_root>/<pid>/status``.
    """
    status = (proc_root / str(pid) / "status").read_text(encoding="ascii")
    uids = next(line for line in status.splitlines() if line.startswith("Uid:"))
    return frozenset(uids.split()[1:])
