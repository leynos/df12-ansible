#!/usr/bin/env python3
"""Put a real journald into, and out of, the memory-only state.

The Molecule scenario runs this inside its container. It puts the persistent
journal on a small tmpfs, uses up the room one new journal file needs, and
writes until journald gives up on the disk and logs to ``/run`` only, which is
what a full disk does to a host. Nothing here mocks journald.

Subcommands: ``small``, ``trip``, ``fill``, ``release``, ``watchdog``,
``cursors``, ``missing``, ``restore`` and ``state``.
"""

from __future__ import annotations

import json
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed argv, no shell.
import sys
import time
from pathlib import Path

PERSISTENT = Path("/var/log/journal")
FLAG = Path("/run/systemd/journal/flushed")
RUNTIME = Path("/run/log/journal")
DROPIN = Path("/etc/systemd/journald.conf.d/95-flush-fixture.conf")
WATCHDOG = Path("/etc/systemd/system/systemd-journald.service.d/95-flush-fixture.conf")
BALLAST = PERSISTENT / "ballast"
SOCKETS = (
    "systemd-journald.socket",
    "systemd-journald-dev-log.socket",
    "systemd-journald-audit.socket",
)
KEEP_FREE = "50M"
FILE_SIZE = "8M"
SMALL_SIZE = "80M"
FREE_LEFT_KIB = 1024
ALLOCATION_ATTEMPTS = 100


def sh(*argv: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run a command and capture its output.

    Parameters
    ----------
    *argv : str
        The command and its arguments; no shell is involved.
    check : bool
        Whether a non-zero exit status raises. Defaults to True.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The finished command.

    Raises
    ------
    subprocess.CalledProcessError
        If a checked command fails. Its error output is attached as a note, so
        the traceback shows the reason.
    """
    try:
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv.
            argv, capture_output=True, text=True, check=check
        )
    except subprocess.CalledProcessError as error:
        error.add_note(f"stderr: {error.stderr.strip()}")
        raise


def free_kib() -> int:
    """Return the free space on the persistent journal's file system, in KiB.

    Returns
    -------
    int
        Free space in KiB.
    """
    return int(sh("df", "-k", "--output=avail", str(PERSISTENT)).stdout.split()[-1])


def write_messages(count: int, tag: str) -> None:
    """Send *count* log messages through ``systemd-cat`` under *tag*.

    Each message is about 300 bytes, so it fills the journal fast. Nothing is
    returned; the messages land in whichever journal journald is writing to.
    A ``systemd-cat`` that cannot be launched raises ``OSError``, and writing to
    one that has closed its input raises ``BrokenPipeError``; a missing input
    pipe ends the process. Its exit status is not checked.

    Parameters
    ----------
    count : int
        How many messages to send.
    tag : str
        The syslog identifier they carry, which the cases search for.
    """
    with subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv.
        ["/usr/bin/systemd-cat", "-t", tag], stdin=subprocess.PIPE, text=True
    ) as child:
        if child.stdin is None:
            sys.exit("systemd-cat gave no stdin")
        for index in range(count):
            child.stdin.write(f"{tag} {index} {'x' * 300}\n")
        child.stdin.close()


def small() -> None:
    """Move the persistent journal onto a small tmpfs with a high reserve."""
    DROPIN.parent.mkdir(parents=True, exist_ok=True)
    DROPIN.write_text(
        "[Journal]\n"
        f"SystemKeepFree={KEEP_FREE}\nSystemMaxUse=1G\nSystemMaxFileSize={FILE_SIZE}\n"
        "RateLimitIntervalSec=0\nRuntimeMaxUse=2G\nRuntimeKeepFree=1M\n"
        "Storage=persistent\n",
        encoding="utf-8",
    )
    sh("systemctl", "stop", "systemd-journald.service", *SOCKETS, check=False)
    sh("umount", str(PERSISTENT), check=False)
    PERSISTENT.mkdir(parents=True, exist_ok=True)
    sh("mount", "-t", "tmpfs", "-o", f"size={SMALL_SIZE}", "tmpfs", str(PERSISTENT))
    sh("systemctl", "start", *SOCKETS[:2], "systemd-journald.service")
    sh("journalctl", "--flush")


def use_up_room(name: str) -> None:
    """Allocate ballast until only ``FREE_LEFT_KIB`` is free.

    journald writes while this runs, so the free space may have changed by the
    time a measurement is used, in either direction. A failed allocation is
    removed, and after every attempt the space is measured again.

    Parameters
    ----------
    name : str
        The start of the ballast files' names, which ``release`` removes.

    If there is still room to take after ``ALLOCATION_ATTEMPTS``, the process
    ends with what ``fallocate`` last said.
    """
    complaint = ""
    for attempt in range(ALLOCATION_ATTEMPTS):
        excess = free_kib() - FREE_LEFT_KIB
        if excess <= 0:
            return
        ballast = PERSISTENT / f"{name}-{attempt}"
        done = sh("fallocate", "-l", f"{excess}K", str(ballast), check=False)
        if done.returncode != 0:
            complaint = done.stderr.strip()
            ballast.unlink(missing_ok=True)
    sys.exit(f"the free space never held still: {complaint}")


def trip() -> None:
    """Use up the room for a new file, then write until journald gives up on disk."""
    sh("fallocate", "-l", "40M", str(BALLAST))
    write_messages(30000, "fixture-pre")
    for round_number in range(8):
        # Again each round: journald may have vacuumed and made room since.
        use_up_room(f"ballast{round_number}")
        write_messages(100000, "fixture-trip")
        time.sleep(1)
        if not FLAG.exists():
            return
    sys.exit("journald never fell back to the runtime journal")


def release() -> None:
    """Give the persistent file system room again, as freeing disk space would.

    journald caches the file system's free space for 30 seconds, and a flush
    inside that window vacuums archived persistent files down to the old, tiny
    limit. Nothing waits here: the recovery script is what must wait it out, and
    the cases check that it does.
    """
    sh("mount", "-o", "remount,size=4G", str(PERSISTENT))
    for path in PERSISTENT.glob("ballast*"):
        path.unlink()


def watchdog(seconds: str) -> None:
    """Shorten journald's watchdog so a modest flush outlasts it.

    This writes a drop-in for ``systemd-journald.service``, reloads systemd and
    restarts journald, which changes the watchdog for the whole container until
    ``restore`` removes the drop-in. A drop-in that cannot be written raises
    ``OSError``. If ``daemon-reload`` or the restart fails,
    ``subprocess.CalledProcessError`` is raised and the drop-in stays in place
    until ``restore`` removes it.

    Parameters
    ----------
    seconds : str
        The value for ``WatchdogSec``, in seconds.
    """
    WATCHDOG.parent.mkdir(parents=True, exist_ok=True)
    WATCHDOG.write_text(f"[Service]\nWatchdogSec={seconds}\n", encoding="utf-8")
    sh("systemctl", "daemon-reload")
    sh("systemctl", "restart", "systemd-journald.service")


def cursors(path: str) -> None:
    """Record the cursor of every entry in the persistent journal.

    A cursor identifies one entry, so a later ``missing`` can tell whether any
    of these entries has gone, which a count of entries cannot.

    Parameters
    ----------
    path : str
        The file to write, one cursor per line.
    """
    Path(path).write_text("\n".join(persistent_cursors()) + "\n", encoding="utf-8")


def persistent_cursors() -> list[str]:
    """List the cursor of every entry in the persistent journal.

    Returns
    -------
    list[str]
        The cursors.
    """
    done = sh(
        "journalctl",
        f"--directory={PERSISTENT}",
        "--no-pager",
        "-o",
        "json",
        "--output-fields=SYSLOG_IDENTIFIER",
    )
    return [json.loads(line)["__CURSOR"] for line in done.stdout.splitlines() if line]


def missing(path: str) -> None:
    """Print how many recorded cursors the persistent journal no longer holds.

    Parameters
    ----------
    path : str
        A file written by ``cursors``.
    """
    recorded = [c for c in Path(path).read_text(encoding="utf-8").split() if c]
    present = set(persistent_cursors())
    print(
        json.dumps({
            "recorded": len(recorded),
            "missing": sum(1 for c in recorded if c not in present),
        })
    )


def restore() -> None:
    """Undo everything: the watchdog, the tmpfs, the drop-in and the runtime journal."""
    WATCHDOG.unlink(missing_ok=True)
    DROPIN.unlink(missing_ok=True)
    sh("systemctl", "daemon-reload")
    sh("systemctl", "stop", "systemd-journald.service", *SOCKETS, check=False)
    sh("umount", str(PERSISTENT), check=False)
    shutil.rmtree(RUNTIME, ignore_errors=True)
    FLAG.unlink(missing_ok=True)
    sh("systemctl", "start", *SOCKETS[:2], "systemd-journald.service")
    sh("journalctl", "--flush")


def state() -> None:
    """Print what a verifying task needs to know as one JSON object."""
    files = list(RUNTIME.rglob("*.journal*")) if RUNTIME.is_dir() else []
    runtime = sum(p.stat().st_size for p in files)
    # An archived file has an "@" in its name; only those can be vacuumed.
    active = sum(p.stat().st_size for p in files if "@" not in p.name)
    invocation = sh(
        "systemctl", "show", "systemd-journald.service", "-p", "InvocationID", "--value"
    )
    print(
        json.dumps({
            "flushed": FLAG.exists(),
            "runtime_bytes": runtime,
            "active_bytes": active,
            "free_kib": free_kib(),
            "invocation": invocation.stdout.strip(),
        })
    )


def main(argv: list[str]) -> None:
    """Dispatch the subcommand named by the first argument.

    Several subcommands change journald's configuration, its storage or its
    watchdog; ``restore`` undoes all of it, so the scenario runs it last.

    An unknown subcommand, or a known one with the wrong number of words, ends
    the process with the module's usage text and status 1, except that
    ``fill``, ``watchdog``, ``cursors`` and ``missing`` check only their first
    word: a missing argument raises ``IndexError``, extra ones are ignored, and
    a ``fill`` count that is not a number raises ``ValueError``. A subcommand
    that fails raises what it met, such as ``subprocess.CalledProcessError`` or
    ``OSError``, so the process ends with a traceback and a non-zero status;
    ``trip`` ends with a message and status 1 if journald never falls back, or
    if the free space never holds still long enough to be used up.
    Commands run with ``check=False``, which stop units and unmount, may fail
    without effect on the status.

    Parameters
    ----------
    argv : list[str]
        The subcommand and its arguments: ``fill COUNT TAG``,
        ``watchdog SECONDS``, ``cursors PATH``, ``missing PATH``, or one of
        ``small``, ``trip``, ``release``, ``restore`` and ``state``.
    """
    commands = {
        "small": small,
        "trip": trip,
        "release": release,
        "restore": restore,
        "state": state,
    }
    if argv[:1] == ["fill"]:
        write_messages(int(argv[1]), argv[2])
    elif argv[:1] == ["watchdog"]:
        watchdog(argv[1])
    elif argv[:1] == ["cursors"]:
        cursors(argv[1])
    elif argv[:1] == ["missing"]:
        missing(argv[1])
    elif len(argv) == 1 and argv[0] in commands:
        commands[argv[0]]()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
