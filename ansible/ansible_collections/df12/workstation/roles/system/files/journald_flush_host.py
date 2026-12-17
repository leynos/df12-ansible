"""The host side of the journald flush recovery: files, commands, clock, log.

Everything here is a thin wrapper over the operating system, gathered into an
``Environment`` so the tests can replace it. ``journald_flush_recovery`` holds
the logic that uses it.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed argv, no shell.
import sys
import syslog
import time
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

TAG = "journald-flush-recovery"
FLUSH_TIMEOUT_SECONDS = 1800.0
QUERY_TIMEOUT_SECONDS = 30.0
ERROR, NOTICE, INFO = 3, 5, 6


@dataclasses.dataclass(frozen=True, slots=True)
class Paths:
    """Where journald keeps its files, and where the script keeps its own."""

    runtime_root: Path
    persistent_dir: Path
    flag: Path
    state_dir: Path


@dataclasses.dataclass(frozen=True, slots=True)
class Completed:
    """What a command reported."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


def run_command(argv: list[str], timeout: float) -> Completed:
    """Run *argv* and capture its output; a missing tool or a timeout is a failure.

    Parameters
    ----------
    argv : list[str]
        The command and its arguments.
    timeout : float
        Seconds before the command is abandoned.

    Returns
    -------
    Completed
        Exit status and output; 127 when the tool is missing, 124 on timeout.
    """
    try:
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - argv list built by this script.
            argv, capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError:
        return Completed(127, stderr=f"{argv[0]}: not found")
    except subprocess.TimeoutExpired:
        return Completed(124, stderr=f"{argv[0]}: no answer after {timeout:.0f}s")
    return Completed(done.returncode, done.stdout, done.stderr)


def file_system_space(path: Path) -> tuple[int, int]:
    """Return available and total bytes of the file system holding *path*.

    Parameters
    ----------
    path : Path
        A path on the file system; a missing one is looked up through its
        nearest existing parent.

    Returns
    -------
    tuple[int, int]
        Bytes available to unprivileged users, and the file system's size.
    """
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    stats = os.statvfs(probe)
    return stats.f_bavail * stats.f_frsize, stats.f_blocks * stats.f_frsize


def emit_line(priority: int, text: str) -> None:
    """Log one line to the journal, and to the terminal when run from one.

    The line goes through ``syslog(3)``, not stdout. A flush that kills journald
    breaks the service's stdout stream to it, and the failure line is the one a
    person most needs to find; ``/dev/log`` is a socket systemd holds across the
    restart, so a line sent through it is delivered to the new journald.

    Parameters
    ----------
    priority : int
        The syslog priority: 3 error, 5 notice, 6 info.
    text : str
        The message, without the identifier.
    """
    syslog.openlog(TAG, 0, syslog.LOG_DAEMON)
    syslog.syslog(priority, text)
    if sys.stdout.isatty():
        sys.stdout.write(f"{TAG}: {text}\n")


@dataclasses.dataclass(frozen=True, slots=True)
class Environment:
    """The host's files, tools, clock and log, replaceable in tests."""

    paths: Paths
    runner: cabc.Callable[[list[str], float], Completed] = run_command
    free_space: cabc.Callable[[Path], tuple[int, int]] = file_system_space
    now: cabc.Callable[[], float] = time.time
    emit: cabc.Callable[[int, str], None] = emit_line
    sleep: cabc.Callable[[float], None] = time.sleep
