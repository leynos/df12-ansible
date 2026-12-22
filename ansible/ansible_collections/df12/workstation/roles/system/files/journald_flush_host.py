"""The host side of the journald flush recovery: commands, files, clock, log.

Everything here is a thin wrapper over the operating system, gathered into an
``Environment`` so the tests can replace it, and the one place that knows the
argument vectors of the tools the script runs. ``Paths`` says where the files
are and ``Files`` is the adapter every file operation goes through, so no other
module of the script touches the file system itself.
``journald_flush_recovery`` holds the logic that uses it.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed argv, no shell.
import sys
import syslog
import time
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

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
    machine_id_file: Path = dataclasses.field(
        default_factory=lambda: Path("/etc/machine-id")
    )


@dataclasses.dataclass(frozen=True, slots=True)
class Completed:
    """What a command reported."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


def flush_command() -> list[str]:
    """Build the command that returns journald to persistent storage.

    Returns
    -------
    list[str]
        The argument vector.
    """
    return ["journalctl", "--flush"]


def vacuum_command(directory: Path, limit: int) -> list[str]:
    """Build the command that trims one journal directory to *limit* bytes.

    ``--directory`` keeps ``journalctl`` to that directory: without it the
    vacuum would also trim the persistent journal.

    Parameters
    ----------
    directory : Path
        The journal directory to trim.
    limit : int
        The size to trim it to, in bytes.

    Returns
    -------
    list[str]
        The argument vector.
    """
    return ["journalctl", f"--directory={directory}", f"--vacuum-size={limit}B"]


def unit_property_command(unit: str, name: str) -> list[str]:
    """Build the command that reads one property of a unit.

    Parameters
    ----------
    unit : str
        The unit's name.
    name : str
        The property.

    Returns
    -------
    list[str]
        The argument vector.
    """
    return ["systemctl", "show", unit, f"--property={name}", "--value"]


def config_command() -> list[str]:
    """Build the command that prints journald's effective configuration.

    Returns
    -------
    list[str]
        The argument vector.
    """
    return ["systemd-analyze", "cat-config", "systemd/journald.conf"]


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


def _read_text(path: Path) -> str:
    """Read a UTF-8 file.

    Returns
    -------
    str
        Its contents.
    """
    return path.read_text(encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    """Replace a UTF-8 file's contents, making its directory if need be."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _remove(path: Path) -> None:
    """Remove a file; one that is already absent is not an error."""
    path.unlink(missing_ok=True)


def _find_files(directory: Path, pattern: str) -> list[Path]:
    """List the files in *directory* matching *pattern*, sorted by name.

    Returns
    -------
    list[Path]
        The files; none when the directory is missing.
    """
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.glob(pattern) if p.is_file())


def _file_size(path: Path) -> int:
    """Return a file's length in bytes.

    Returns
    -------
    int
        The length.
    """
    return path.stat().st_size


@dataclasses.dataclass(frozen=True, slots=True)
class Files:
    """The file operations the script needs, replaceable in tests.

    ``read_text`` and ``write_text`` are UTF-8, and ``write_text`` makes the
    directory if need be. ``remove`` accepts an absent file. ``find`` lists the
    files in a directory matching a glob, sorted by name, and none when the
    directory is missing. Failures raise ``OSError``.
    """

    exists: cabc.Callable[[Path], bool] = Path.exists
    is_dir: cabc.Callable[[Path], bool] = Path.is_dir
    read_text: cabc.Callable[[Path], str] = _read_text
    write_text: cabc.Callable[[Path, str], None] = _write_text
    remove: cabc.Callable[[Path], None] = _remove
    find: cabc.Callable[[Path, str], list[Path]] = _find_files
    size: cabc.Callable[[Path], int] = _file_size


@dataclasses.dataclass(frozen=True, slots=True)
class Environment:
    """The host's files, tools, clock and log, replaceable in tests."""

    paths: Paths
    files: Files = dataclasses.field(default_factory=Files)
    runner: cabc.Callable[[list[str], float], Completed] = run_command
    free_space: cabc.Callable[[Path], tuple[int, int]] = file_system_space
    now: cabc.Callable[[], float] = time.time
    emit: cabc.Callable[[int, str], None] = emit_line
    sleep: cabc.Callable[[float], None] = time.sleep
