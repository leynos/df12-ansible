"""Read one snapshot of procfs for ``lody-session-tree``.

The module is the command's only procfs reader: it turns each process directory
into a row and drops any process that exits mid-read, because a vanished PID is
ordinary on a busy host rather than a diagnostic failure.
"""

import dataclasses
from pathlib import Path


@dataclasses.dataclass(slots=True)
class Process:
    """One process-table row read from procfs."""

    pid: int
    parent: int
    name: str
    state: str
    start: int
    threads: int
    rss: int
    argv: list[str]


def snapshot(proc_root: Path = Path("/proc")) -> dict[int, Process]:
    """Read one snapshot of a live process table.

    Parameters
    ----------
    proc_root : Path
        Process table, injectable for hermetic tests.

    Returns
    -------
    dict[int, Process]
        Rows keyed by PID. A process that exits during the read is omitted.
    """
    processes = {}
    for path in proc_root.iterdir():
        if not path.name.isdigit():
            continue
        row = _read_process(path, int(path.name))
        if row is not None:
            processes[row.pid] = row
    return processes


def _read_process(path: Path, pid: int) -> Process | None:
    """Read one row, tolerating a process that exits in the middle of it.

    Parameters
    ----------
    path : Path
        The process's directory under ``/proc``.
    pid : int
        Process identifier taken from the directory name.

    Returns
    -------
    Process | None
        The parsed row, or ``None`` when any required file is unusable.
    """
    try:
        raw = (path / "stat").read_text(encoding="utf-8", errors="replace")
        fields = raw[raw.rfind(")") + 2 :].split()
        argv = (path / "cmdline").read_bytes().decode(errors="replace").split("\0")
        return Process(
            pid,
            int(fields[1]),
            (path / "comm").read_text(encoding="utf-8", errors="replace").strip(),
            fields[0],
            int(fields[19]),
            int(fields[17]),
            int(fields[21]),
            argv,
        )
    except (OSError, ValueError, IndexError):
        return None
