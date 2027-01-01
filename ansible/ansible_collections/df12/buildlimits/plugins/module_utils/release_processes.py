# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Find whether a running process comes from a tool environment.

A console script starts with the absolute path of its environment's
interpreter, so the supervisor, its compiler shim and every adapter name their
release in their command line for as long as they run. Loaded extension modules
name it in the memory map as well.
"""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PROC = Path("/proc")


def _mentions(process: Path, needles: tuple[bytes, ...]) -> bool:
    """Report whether one process names any of *needles*.

    The command line is readable for every process, and a failure to read it
    is raised. The memory map of a process that has made itself undumpable,
    such as a key agent, cannot be read even by its owner; no Python script of
    ours does that.

    Returns
    -------
    bool
        True when the process runs from one of the paths.

    Raises
    ------
    PermissionError
        If the command line cannot be read.
    """
    for name in ("cmdline", "maps"):
        try:
            content = (process / name).read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            return False
        except PermissionError:
            if name == "cmdline":
                raise
            continue
        if any(needle in content for needle in needles):
            return True
    return False


def scanner(uid: int | None = None, proc: Path = PROC) -> cabc.Callable[[Path], bool]:
    """Return a test of whether a process of *uid* runs from a directory.

    Parameters
    ----------
    uid : int | None
        The user whose processes are examined; this process's user by default.
    proc : Path
        The process filesystem.

    Returns
    -------
    Callable[[Path], bool]
        The test.
    """
    owner = os.getuid() if uid is None else uid

    def in_use(directory: Path) -> bool:
        """Report whether a process runs from *directory*.

        Returns
        -------
        bool
            True when one does.
        """
        spellings = {str(directory), os.path.realpath(directory)}
        needles = tuple(os.fsencode(f"{spelling}/") for spelling in spellings)
        for process in proc.iterdir():
            if not process.name.isdigit() or int(process.name) == os.getpid():
                continue
            try:
                if process.stat().st_uid != owner:
                    continue
            except (FileNotFoundError, ProcessLookupError):
                continue
            if _mentions(process, needles):
                return True
        return False

    return in_use
