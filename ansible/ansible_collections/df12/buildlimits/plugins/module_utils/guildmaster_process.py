# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Read the identity and argument vector of a unit's main process.

The argument vector of a running process is the evidence for the capacity it
was started with, and it lasts as long as the process does. It is only
evidence for the process that was read, so the reader returns the process's
start time with it and refuses a process that changed while being read.

The vector is also only evidence for the unit while that process is still the
unit's main process. :func:`read_unit_main_process` reads the process the
first unit read names, and :func:`attribute_argv` accepts that read only if
the unit's recheck names the same main process.
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    guildmaster_argv,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.systemd_show import (
    optional_int,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

# Fields before ``state`` in ``/proc/<pid>/stat`` are ``pid`` and ``comm``;
# ``starttime`` is field 22 and ``state`` field 3, so it is the 20th field
# after the parenthesised command name.
_START_TIME_INDEX = 19


class ProcessReadError(Exception):
    """The main process could not be read as one stable, identifiable process."""


class MainProcess(typ.NamedTuple):
    """One read of a process.

    Attributes
    ----------
    pid : int
        The process identifier that was read.
    start_ticks : int
        The process's start time in clock ticks after boot, which tells two
        processes that reuse one identifier apart.
    argv : tuple[str, ...]
        The argument vector, program name first.

    Examples
    --------
    >>> MainProcess(812, 99, ("guildmaster", "--tokens=2")).argv[1]
    '--tokens=2'
    """

    pid: int
    start_ticks: int
    argv: tuple[str, ...]


def _start_ticks(proc_root: Path, pid: int) -> int:
    """Read the process's start time from its ``stat`` file.

    Returns
    -------
    int
        Clock ticks after boot at which the process started.

    Raises
    ------
    ProcessReadError
        If the file cannot be read or parsed.
    """
    try:
        text = (proc_root / str(pid) / "stat").read_text(encoding="utf-8")
        # `comm` may contain spaces and parentheses, so split after the last.
        return int(text.rpartition(")")[2].split()[_START_TIME_INDEX])
    except (OSError, ValueError, IndexError) as error:
        msg = f"cannot read the start time of process {pid}: {error}"
        raise ProcessReadError(msg) from error


def _cmdline(proc_root: Path, pid: int) -> tuple[str, ...]:
    """Read the process's argument vector.

    Returns
    -------
    tuple[str, ...]
        The arguments, program name first.

    Raises
    ------
    ProcessReadError
        If the process is gone, unreadable or has no arguments, as a zombie
        has none.
    """
    try:
        raw = (proc_root / str(pid) / "cmdline").read_bytes()
    except OSError as error:
        msg = f"cannot read the command line of process {pid}: {error}"
        raise ProcessReadError(msg) from error
    if not raw:
        msg = f"process {pid} has an empty command line"
        raise ProcessReadError(msg)
    # The kernel terminates each argument with a NUL, including the last.
    parts = raw.removesuffix(b"\0").split(b"\0")
    return tuple(part.decode("utf-8", errors="replace") for part in parts)


def read_main_process(proc_root: Path, pid: int) -> MainProcess:
    """Read a process's argument vector, bound to its start time.

    The start time is read before and after the command line. A process that
    exited and whose identifier was reused between the reads has a different
    start time, so the vector is never attributed to the wrong process.

    Parameters
    ----------
    proc_root : Path
        The proc file system, normally ``/proc``.
    pid : int
        The unit's ``MainPID``.

    Returns
    -------
    MainProcess
        The process's identity and argument vector.

    Raises
    ------
    ProcessReadError
        If the process cannot be read, or changed while it was being read.
    """
    before = _start_ticks(proc_root, pid)
    argv = _cmdline(proc_root, pid)
    after = _start_ticks(proc_root, pid)
    if before != after:
        msg = f"process {pid} was replaced while its command line was read"
        raise ProcessReadError(msg)
    return MainProcess(pid=pid, start_ticks=after, argv=argv)


class ProcessRead(typ.NamedTuple):
    """The unit's main process as read between two reads of the unit.

    Attributes
    ----------
    process : MainProcess | None
        The process, or ``None`` when it could not be read.
    error : str
        Why *process* is ``None``, or an empty string.

    Examples
    --------
    >>> ProcessRead(None, "the active unit reports no MainPID").error
    'the active unit reports no MainPID'
    """

    process: MainProcess | None
    error: str


class ArgvEvidence(typ.NamedTuple):
    """What a main process's argument vector says about the unit's pool.

    Attributes
    ----------
    capacity : int | None
        The capacity the vector names, or ``None`` when it names none or does
        not describe the unit's running pool.
    error : str
        Why *capacity* is ``None``, or an empty string when it is not.
    argv : tuple[str, ...]
        The vector that was read, or empty when none was.

    Examples
    --------
    >>> ArgvEvidence(4, "", ("guildmaster", "--tokens=4")).capacity
    4
    """

    capacity: int | None
    error: str
    argv: tuple[str, ...]


def read_unit_main_process(properties: dict[str, str], proc_root: Path) -> ProcessRead:
    """Read the process that a unit read names as the unit's main process.

    Parameters
    ----------
    properties : dict[str, str]
        The unit's ``systemctl show`` properties, including ``ActiveState``
        and ``MainPID``.
    proc_root : Path
        The proc file system, normally ``/proc``.

    Returns
    -------
    ProcessRead
        The process, or the reason it was not read. A unit that is not active
        has no process to read and reports no error: its state is the finding.

    Examples
    --------
    >>> from pathlib import Path
    >>> read_unit_main_process({"ActiveState": "inactive"}, Path("/proc"))
    ProcessRead(process=None, error='')
    """
    if properties.get("ActiveState", "") != "active":
        return ProcessRead(None, "")
    pid = optional_int(properties.get("MainPID")) or 0
    if pid <= 0:
        return ProcessRead(None, "the active unit reports no MainPID")
    try:
        return ProcessRead(read_main_process(proc_root, pid), "")
    except ProcessReadError as error:
        return ProcessRead(None, str(error))


def _unattributed_reason(first: dict[str, str], read: ProcessRead) -> str:
    """Explain why no process was read for a unit that is now active.

    Returns
    -------
    str
        The read's own error, or the state the unit was first read in.
    """
    return read.error or (
        f"the unit was {first.get('ActiveState', '')} when its main "
        "process was first read"
    )


def attribute_argv(
    first: dict[str, str], latest: dict[str, str], read: ProcessRead
) -> ArgvEvidence:
    """Decide whether a process read describes the unit's running pool.

    The read counts only if the unit was still active on the same main process
    when it was checked again, so that a restart in the gap cannot attribute
    one process's argument vector to another.

    Parameters
    ----------
    first : dict[str, str]
        The unit read that named the process.
    latest : dict[str, str]
        The unit read that followed the process read.
    read : ProcessRead
        What :func:`read_unit_main_process` returned for *first*.

    Returns
    -------
    ArgvEvidence
        The capacity the vector names, the reason it names none, and the
        vector that was read.

    Examples
    --------
    >>> unit = {"ActiveState": "active", "MainPID": "812"}
    >>> process = MainProcess(812, 99, ("guildmaster", "--tokens=4"))
    >>> attribute_argv(unit, unit, ProcessRead(process, "")).capacity
    4
    """
    state = latest.get("ActiveState", "")
    if state != "active":
        return ArgvEvidence(None, f"the unit is {state}, not active", ())
    if read.process is None:
        return ArgvEvidence(None, _unattributed_reason(first, read), ())
    argv = read.process.argv
    first_pid, latest_pid = first.get("MainPID", ""), latest.get("MainPID", "")
    if first_pid != latest_pid:
        reason = f"MainPID changed from {first_pid} to {latest_pid} during the read"
        return ArgvEvidence(None, reason, argv)
    try:
        return ArgvEvidence(guildmaster_argv.capacity_from_argv(argv), "", argv)
    except guildmaster_argv.ArgvError as error:
        reason = f"the command line {list(argv)!r} names no capacity: {error}"
        return ArgvEvidence(None, reason, argv)
