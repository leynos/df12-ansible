#!/usr/bin/python3
"""Inotify primitives for the per-UID quota isolation proof.

The proof needs the kernel's own answer, so the operations that add and count
watches go through ``ctypes`` rather than a wrapper command: only the exact
``ENOSPC`` of an exhausted per-UID budget proves the quota was reached, and
``inotifywait`` reports neither the held count nor that errno.

Every function here is either a query (``watch_count``, ``engine_watches``) or
an explicitly named mutation (``hold``, ``probe``), and each reports its
observation instead of raising, so the caller can say which check failed.
``hold`` spends the budget of whichever UID runs it, and
:func:`exhausting_holder` is the only way the proof starts it, so the dedicated
account is named in exactly one place.

Transient scopes under the owner's manager live in
``codegraph_fixture_scopes``, which builds them in the build-limits
supervisor's own shape.
"""

from __future__ import annotations

import contextlib

# A deliberate, container-only exception to the rule against `ctypes`: the
# standard library has no inotify binding, and this proof needs the exact
# `ENOSPC` of an exhausted per-UID budget, which `inotifywait` cannot report.
import ctypes
import errno
import json
import os
import pathlib
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import time
import typing as typ

from codegraph_fixture_systemd import owner_argv

if typ.TYPE_CHECKING:
    import collections.abc as cabc

IN_ATTRIB = 0x4
READY_TIMEOUT_SECONDS = 15
COMMAND_TIMEOUT_SECONDS = 20
HOLD_TIMEOUT_SECONDS = 90
HOLD_POLL_SECONDS = 0.2
READY_FILE = pathlib.Path("/var/lib/codegraph/inotify-ready.json")
WATCH_PREFIX = "inotify wd:"


def add_watch(descriptor: int, path: str) -> int:
    """Add one watch and return the errno, or zero on success.

    Parameters
    ----------
    descriptor : int
        An inotify instance created by ``inotify_init1``.
    path : str
        The directory to watch for attribute changes.

    Returns
    -------
    int
        ``0`` when the watch was added; otherwise the ``errno`` value.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.inotify_add_watch(descriptor, path.encode(), IN_ATTRIB) >= 0:
        return 0
    return ctypes.get_errno()


def publish(path: pathlib.Path, report: dict[str, object]) -> None:
    """Write *report* so the polling parent never reads it half-written."""
    staging = path.with_name(f"{path.name}.tmp")
    staging.write_text(json.dumps(report), encoding="utf-8")
    staging.replace(path)


def hold(ready_file: pathlib.Path) -> int:
    """Add watches until the kernel refuses, then hold them until released.

    The watches belong to whichever UID runs this function, which is the point:
    the isolation check runs it as ``codegraph``.

    Parameters
    ----------
    ready_file : pathlib.Path
        Where the exhaustion report is published. While it exists the watches
        are held; the parent removes it to release this process.

    Returns
    -------
    int
        Zero once the quota was exhausted and later released; one if the kernel
        refused for a reason other than the quota.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    descriptor = libc.inotify_init1(0)
    if descriptor < 0:
        error = ctypes.get_errno()
        publish(ready_file, {"watches": 0, "errno": error})
        return 1
    watches = 0
    failure = 0
    for root, _directories, _files in os.walk("/usr"):
        failure = add_watch(descriptor, root)
        if failure:
            break
        watches += 1
    publish(
        ready_file,
        {
            "watches": watches,
            "errno": failure,
            "name": errno.errorcode.get(failure, ""),
        },
    )
    deadline = time.monotonic() + HOLD_TIMEOUT_SECONDS
    while ready_file.exists() and time.monotonic() < deadline:
        time.sleep(HOLD_POLL_SECONDS)
    return 0 if failure == errno.ENOSPC else 1


def probe() -> int:
    """Add one watch as the calling UID.

    Returns
    -------
    int
        Zero when the kernel accepted the watch.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    descriptor = libc.inotify_init1(0)
    if descriptor < 0:
        print(json.dumps({"errno": ctypes.get_errno()}))
        return 1
    failure = add_watch(descriptor, "/")
    print(json.dumps({"errno": failure}))
    return 0 if failure == 0 else 1


def watch_count(descriptor_directory: pathlib.Path) -> int:
    """Count the inotify watch descriptors recorded in one ``fdinfo`` tree.

    Parameters
    ----------
    descriptor_directory : pathlib.Path
        A process's ``/proc/<pid>/fdinfo`` directory.

    Returns
    -------
    int
        The number of watch descriptors listed, or zero when the directory or
        an entry has vanished -- a process that exited, or closed one
        descriptor, between the status read and this scan held no watch the
        proof needed to count.

    Raises
    ------
    OSError
        Any other failure, such as a permission error. Those are about this
        process's ability to read ``/proc``, not about the engine, and turning
        them into a short count would report an unreadable process as one that
        simply held fewer watches.
    """  # ruff: ignore[docstring-extraneous-exception] - the scan raises it, which Pydoclint does not trace.
    watches = 0
    try:
        infos = list(descriptor_directory.iterdir())
    except (FileNotFoundError, ProcessLookupError):
        return 0
    for info in infos:
        try:
            text = info.read_text(encoding="ascii")
        except (FileNotFoundError, ProcessLookupError):
            # A live engine can close a descriptor before the read; it held no
            # watch, and the count is evidence about the process, not this file.
            continue
        watches += sum(line.startswith(WATCH_PREFIX) for line in text.splitlines())
    return watches


def engine_watches(pid: int) -> dict[str, object]:
    """Count the inotify watches a process holds and report its real UID.

    A process that has exited, or a ``/proc`` entry this container cannot read,
    is reported through ``error`` rather than raised: the caller decides
    whether that is a failed check or a host-state difference.

    Parameters
    ----------
    pid : int
        The process to inspect.

    Returns
    -------
    dict[str, object]
        ``pid``, ``uid`` and ``watches`` for a readable process; otherwise
        ``pid``, a null ``uid`` and an ``error`` naming what could not be read.
    """
    status_path = pathlib.Path(f"/proc/{pid}/status")
    try:
        status = status_path.read_text(encoding="ascii")
    except OSError as error:
        return {
            "pid": pid,
            "uid": None,
            "watches": 0,
            "error": f"{status_path}: {error.strerror}",
        }
    uid_field = next(
        (line for line in status.splitlines() if line.startswith("Uid:")), ""
    )
    field = uid_field.split()
    if len(field) < 2 or not field[1].isdigit():  # ruff: ignore[magic-value-comparison] - a Uid line has two fields.
        return {
            "pid": pid,
            "uid": None,
            "watches": 0,
            "error": f"{status_path} has no readable UID",
        }
    descriptor_directory = pathlib.Path(f"/proc/{pid}/fdinfo")
    try:
        watches = watch_count(descriptor_directory)
    except OSError as error:
        return {
            "pid": pid,
            "uid": None,
            "watches": 0,
            "error": f"{descriptor_directory}: {error.strerror}",
        }
    return {"pid": pid, "uid": int(field[1]), "watches": watches}


def run_bounded(
    argv: list[str], *, as_owner: bool = False
) -> subprocess.CompletedProcess[str]:
    """Run one bounded command, optionally as the owner.

    Parameters
    ----------
    argv : list[str]
        The executable and its arguments, never a shell string.
    as_owner : bool
        Run the command as the Molecule owner with the owner's real groups.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The finished command with decoded output.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - explicit argv vectors, no shell.
        owner_argv(argv) if as_owner else argv,
        capture_output=True,
        check=False,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
        shell=False,
    )


class Held:
    """The holder's report and the process still holding the watches.

    The report alone cannot say whether the watches were held while the
    enclosed block ran: ``hold`` gives up after its own bound, so a slow
    block can finish after the quota was already released. ``alive`` asks the
    live process, and the proof records the answer so a run that outlived the
    holder fails instead of passing on a freed budget.
    """

    def __init__(
        self, report: dict[str, object], holder: subprocess.Popen[bytes]
    ) -> None:
        """Carry one holder's report and the process that produced it."""
        self.report = report
        self._holder = holder

    def alive(self) -> bool:
        """Return whether the holder is still holding its watches.

        Returns
        -------
        bool
            ``True`` while the process that holds the watches has not exited;
            after it has, the quota it spent has been released.
        """
        return self._holder.poll() is None


@contextlib.contextmanager
def exhausting_holder(cli_path: pathlib.Path) -> cabc.Iterator[Held]:
    """Run the exhausting holder as ``codegraph`` for the enclosed block.

    Parameters
    ----------
    cli_path : pathlib.Path
        The installed command, which is re-entered through its ``hold``
        subcommand under the dedicated account.

    Yields
    ------
    Held
        The holder's exhaustion report, once it holds its watches, with the
        process still holding them so the block can ask whether it is alive.

    Raises
    ------
    RuntimeError
        If the holder does not report within the bound.
    """
    READY_FILE.unlink(missing_ok=True)
    with subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - explicit argv vectors, no shell.
        [
            "/usr/sbin/runuser",
            "-u",
            "codegraph",
            "--",
            "/usr/bin/python3",
            str(cli_path),
            "hold",
        ],
        shell=False,
    ) as holder:
        try:
            deadline = time.monotonic() + READY_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                if READY_FILE.exists() and READY_FILE.stat().st_size:
                    reported = json.loads(READY_FILE.read_text(encoding="utf-8"))
                    yield Held(reported, holder)
                    return
                time.sleep(HOLD_POLL_SECONDS)
            message = "the codegraph holder never reported its inotify exhaustion"
            raise RuntimeError(message)
        finally:
            # Removing the report releases the holder; do it before the wait.
            READY_FILE.unlink(missing_ok=True)
            try:
                holder.wait(timeout=COMMAND_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                holder.kill()
