"""Bounded systemd command helpers for the CodeGraph fixture.

The resident engine is a *system* unit running as the dedicated ``codegraph``
user, while the thin clients run as the Molecule owner inside that owner's
user manager. Commands that must reach the owner's manager are wrapped with
``setpriv`` so they carry the owner's real supplementary groups, exactly as a
fresh login session would.
"""

from __future__ import annotations

import os
import pathlib
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import threading
import time
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

SERVICE = "codegraph-engine.service"
SOCKET_PATH = pathlib.Path("/run/codegraph/cg-engine.sock")
OWNER_USER = "cgowner"
OWNER_UID = 1500
OWNER_GID = 1500
OWNER_HOME = pathlib.Path("/home/cgowner")
SYSTEMCTL_TIMEOUT_SECONDS = 5
CLIENT_TIMEOUT_SECONDS = 10
POLL_INTERVAL_SECONDS = 0.05
type Environment = dict[str, str]
type Properties = dict[str, str]


def owner_argv(argv: list[str]) -> list[str]:
    """Wrap a command so it runs as the owner with the owner's real groups.

    Parameters
    ----------
    argv
        Command argument vector to run as the Molecule owner.

    Returns
    -------
    list[str]
        ``setpriv`` argv that drops to the owner, initializes the owner's
        supplementary groups from the group database, and points the command
        at the owner's user manager.
    """
    runtime_directory = f"/run/user/{OWNER_UID}"
    return [
        "/usr/bin/setpriv",
        f"--reuid={OWNER_UID}",
        f"--regid={OWNER_GID}",
        "--init-groups",
        "/usr/bin/env",
        f"HOME={OWNER_HOME}",
        f"XDG_RUNTIME_DIR={runtime_directory}",
        f"DBUS_SESSION_BUS_ADDRESS=unix:path={runtime_directory}/bus",
        "CODEGRAPH_ENGINE=1",
        *argv,
    ]


def run_command(
    argv: list[str], *, check: bool = True, as_owner: bool = False
) -> subprocess.CompletedProcess[bytes]:
    """Run one bounded local command and retain stdout and stderr separately.

    Parameters
    ----------
    argv
        Absolute or system command argv without shell parsing.
    check
        Raise with command diagnostics when a nonzero status is unexpected.
    as_owner
        Run the command as the Molecule owner instead of root.

    Returns
    -------
    subprocess.CompletedProcess[bytes]
        The command result with separate byte streams.

    Raises
    ------
    RuntimeError
        If *check* is true and the command exits unsuccessfully.
    """
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixture commands use explicit argv vectors and never invoke a shell.
        owner_argv(argv) if as_owner else argv,
        capture_output=True,
        check=False,
        env=runtime_environment(),
        timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        shell=False,
    )
    if check and result.returncode != 0:
        message = (
            f"command {argv!r} failed with {result.returncode}: "
            f"{result.stderr.decode(errors='replace')}"
        )
        raise RuntimeError(message)
    return result


def runtime_environment() -> Environment:
    """Build the process environment shared by fixture subprocesses.

    Returns
    -------
    Environment
        A copy of the process environment with the fixed managed-engine mode
        available to transient MCP clients.
    """
    environment = os.environ.copy()
    environment["CODEGRAPH_ENGINE"] = "1"
    return environment


def unit_properties(unit: str, *, user_scope: bool = False) -> Properties:
    """Read systemd properties for one unit.

    Parameters
    ----------
    unit
        Unit name owned by the system manager or, with *user_scope*, by the
        owner's user manager.
    user_scope
        Query the owner's user manager instead of the system manager.

    Returns
    -------
    Properties
        Loaded unit properties, or an empty mapping if systemd cannot query it.
    """
    result = run_command(
        [
            "systemctl",
            *(["--user"] if user_scope else ["--system"]),
            "show",
            unit,
            "--property=LoadState,ActiveState,MainPID,ControlGroup,Restart,RestartUSec,User",
        ],
        check=False,
        as_owner=user_scope,
    )
    if result.returncode != 0:
        return {}
    return {
        key: value
        for line in result.stdout.decode().splitlines()
        if "=" in line
        for key, value in (line.split("=", 1),)
    }


def wait_for(predicate: cabc.Callable[[], bool], description: str) -> None:
    """Poll a fixture condition for a bounded interval.

    Parameters
    ----------
    predicate
        A side-effect-bounded observation that returns true when ready.
    description
        Human-readable condition included in timeout diagnostics.

    Raises
    ------
    RuntimeError
        If the condition does not become true before the bounded deadline.
    """
    deadline = time.monotonic() + CLIENT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if predicate():
            return
        threading.Event().wait(POLL_INTERVAL_SECONDS)
    message = f"timed out waiting for {description}"
    raise RuntimeError(message)
