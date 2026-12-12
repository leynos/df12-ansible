#!/usr/bin/python3
"""Owner-manager transient scopes, in the build-limits supervisor's own shape.

The isolation proof has to show that a full ``codegraph`` inotify budget leaves
the owner's user manager able to run the work it normally runs. A generic
transient scope proves the manager answers; it does not prove the scope
collection path compiler work takes, which is a
``buildlimits-<pid>-g<N>.scope`` inside ``buildlimits-compilers.slice``. These
helpers create exactly that unit and report the properties its own payload
read, so the evidence is about the manager's arrangement of the scope rather
than a name the fixture chose.

:func:`create_manager_scope` is the one mutation. It is named for what it does
rather than presented as evidence, and it returns the properties its own payload
read as the observation that comes with the scope it made.
:func:`wait_for_collection` is the only query: it runs no command that creates
or changes a unit, so it can be repeated without adding side effects to the
evidence.

The process boundary and the monotonic clock are parameters rather than module
globals, so a caller -- and a test -- can supply both. The clock carries its own
sleeper, because a wait that reads time from one collaborator and sleeps through
another can be built half real and half scripted. Each function reports its
observation instead of raising, so a check that could not run is a field the
playbook can name.
"""

from __future__ import annotations

import collections.abc as cabc
import shlex
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import time
import typing as typ

from codegraph_fixture_systemd import owner_argv
from codegraph_fixture_watches import COMMAND_TIMEOUT_SECONDS, HOLD_POLL_SECONDS

type Runner = cabc.Callable[[list[str]], subprocess.CompletedProcess[str]]


class Clock(typ.Protocol):
    """The monotonic time source and sleeper a bounded wait is driven by.

    A caller that must wait in bounded steps supplies both halves together, so
    they travel as one collaborator rather than as two positional callables a
    caller could mismatch. A test supplies its own and advances it without
    spending the budget.
    """

    def now(self) -> float:
        """Return the current monotonic time in seconds."""
        ...

    def sleep(self, seconds: float) -> None:
        """Wait for *seconds*, or record the wait without spending it."""
        ...


# The slice name and unit shape are the build-limits supervisor's published
# contract; the fixture copies them rather than inventing its own.
BUILD_LIMITS_SLICE = "buildlimits-compilers.slice"
SCOPE_PROPERTIES = "ActiveState,Slice,ControlGroup"
COLLECT_TIMEOUT_SECONDS = 15
# `--all` keeps the finished scope listed until the manager collects it, which
# is the transition this proof waits for; without it a collected scope and a
# never-created one would look the same.
UNIT_LISTING = [
    "systemctl",
    "--user",
    "list-units",
    "--all",
    "--no-legend",
    "--plain",
]


def run_bounded(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run one bounded command as the Molecule owner.

    Every command here addresses the owner's user manager, which only the owner
    can reach; running as root would address a manager this scenario never
    creates.

    Parameters
    ----------
    argv : list[str]
        The executable and its arguments, never a shell string.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The finished command with decoded output.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - explicit argv vectors, no shell.
        owner_argv(argv),
        capture_output=True,
        check=False,
        text=True,
        timeout=COMMAND_TIMEOUT_SECONDS,
        shell=False,
    )


def scope_unit_name(pid: int, group: int) -> str:
    """Name a scope the way the build-limits supervisor names its own.

    Parameters
    ----------
    pid : int
        Identifier the supervisor would embed, standing for its process.
    group : int
        Compiler group number, as the supervisor counts them.

    Returns
    -------
    str
        ``buildlimits-<pid>-g<group>.scope``.
    """
    return f"buildlimits-{pid}-g{group}.scope"


def scope_command(pid: int, unit: str) -> list[str]:
    """Build the nested command that creates one build-limits scope.

    A bare ``--scope`` run from the owner's own cgroup would ask its manager to
    move a process it does not own, so the scope is made from inside a
    transient service, as the build-limits supervisor itself does. The scope's
    payload is the property query: a scope is ``active`` only while it has one,
    so asking afterwards would read an inactive unit and prove nothing about
    attachment. ``-p CollectMode=inactive-or-failed`` then lets the scope
    vanish once that payload exits, which is the transition the proof waits
    for.

    Parameters
    ----------
    pid : int
        Identifier to embed in the wrapper unit name.
    unit : str
        The scope unit to create.

    Returns
    -------
    list[str]
        The ``systemd-run`` argv, run as the owner by :func:`run_bounded`.
    """
    query = shlex.join([
        "systemctl",
        "--user",
        "show",
        unit,
        f"--property={SCOPE_PROPERTIES}",
    ])
    return [
        "systemd-run",
        "--user",
        "--wait",
        "--pipe",
        "--collect",
        "--quiet",
        "--service-type=exec",
        f"--unit=cg-buildlimits-wrapper-{pid}.service",
        "systemd-run",
        "--user",
        "--scope",
        "--collect",
        "--quiet",
        "-p",
        "CollectMode=inactive-or-failed",
        f"--slice={BUILD_LIMITS_SLICE}",
        f"--unit={unit}",
        "/bin/sh",
        "-c",
        query,
    ]


def scope_properties(document: str) -> dict[str, str]:
    """Parse ``systemctl show`` output into a property mapping.

    Parameters
    ----------
    document : str
        Lines of ``Key=Value``, as the scope's own payload printed them.

    Returns
    -------
    dict[str, str]
        The properties, keyed by name.
    """
    return {
        key: value
        for line in document.splitlines()
        if "=" in line
        for key, value in (line.split("=", 1),)
    }


def create_manager_scope(
    pid: int, group: int, *, runner: Runner = run_bounded
) -> dict[str, object]:
    """Create a build-limits scope under the owner's manager and read it live.

    The name says what the call does: it asks the owner's manager for a unit, so
    a caller cannot mistake it for evidence gathering. The evidence is the
    properties the scope's own payload printed, returned with the unit name.

    Both ``systemd-run --user`` calls run *as the owner*. The scenario
    bootstraps a user manager for the owner only, so the same command from root
    addresses a manager root does not have and fails with
    ``Transport endpoint is not connected``. Running the outer call through
    ``owner_argv`` costs a ``setpriv`` that is already outside the scope; the
    inner ``--scope`` then moves the payload it owns, which is the arrangement
    being proved.

    Parameters
    ----------
    pid : int
        Identifier to embed in the scope name.
    group : int
        Compiler group number to embed in the scope name.
    runner : Runner
        The process boundary, defaulting to :func:`run_bounded`.

    Returns
    -------
    dict[str, object]
        ``unit`` and the properties the scope's own payload read; otherwise
        ``returncode`` and ``stderr``, or ``error`` when the command did not run.
    """
    unit = scope_unit_name(pid, group)
    try:
        created = runner(scope_command(pid, unit))
    except (OSError, subprocess.SubprocessError) as error:
        return {"unit": unit, "error": f"scope creation failed: {error}"}
    if created.returncode != 0:
        return {
            "unit": unit,
            "returncode": created.returncode,
            "stderr": created.stderr.strip(),
        }
    return {"unit": unit, **scope_properties(created.stdout)}


class SystemClock(Clock):
    """The host's real monotonic clock and sleeper.

    It names ``Clock`` as its base rather than merely matching it, so the
    ``override`` markers below are checked against the protocol they implement.
    """

    @typ.override
    def now(self) -> float:
        """Return the host's monotonic time.

        Returns
        -------
        float
            Seconds from an arbitrary fixed point, monotonic within a run.
        """
        return time.monotonic()

    @typ.override
    def sleep(self, seconds: float) -> None:
        """Wait on the host for *seconds*."""
        time.sleep(seconds)


def listing_verdict(
    listing: subprocess.CompletedProcess[str], unit: str
) -> tuple[bool, str | None]:
    """Classify one manager listing against the unit the wait is following.

    The wait makes two different questions of one listing, and asking them in
    one place keeps the bounded loop to a single decision. A listing that
    carries the unit is a reading -- the scope exists and has not been collected
    -- so it clears any earlier failure; a listing that could not be read says
    nothing about the unit and keeps its own diagnostic.

    Returns
    -------
    tuple[bool, str | None]
        Whether the unit is gone, and the manager's diagnostic when the listing
        itself could not be read.
    """
    if listing.returncode != 0:
        return False, (
            f"scope query failed: status {listing.returncode}: {listing.stderr.strip()}"
        )
    return unit not in listing.stdout, None


def wait_for_collection(
    unit: str,
    timeout_seconds: float = COLLECT_TIMEOUT_SECONDS,
    *,
    runner: Runner = run_bounded,
    clock: Clock | None = None,
) -> dict[str, object]:
    """Wait for a finished transient unit to disappear from the owner's manager.

    This only reads the manager's unit list, so a timeout here adds no unit and
    changes nothing the proof later reports. The clock is a parameter rather
    than a module lookup so a test that must not spend the budget supplies one
    it advances itself.

    Parameters
    ----------
    unit : str
        The unit expected to be collected.
    timeout_seconds : float
        How long to keep asking before reporting the timeout.
    runner : Runner
        The process boundary, defaulting to :func:`run_bounded`.
    clock : Clock | None
        Time source and sleeper, defaulting to the host's own.

    Returns
    -------
    dict[str, object]
        ``collected_after_seconds`` when the unit is gone; otherwise ``unit``
        with ``timeout``, plus ``error`` when the last listing that failed is
        why no answer was read.
    """
    source = SystemClock() if clock is None else clock
    started = source.now()
    failure: str | None = None
    while source.now() - started < timeout_seconds:
        try:
            listing = runner(UNIT_LISTING)
        except (OSError, subprocess.SubprocessError) as error:
            return {
                "unit": unit,
                "timeout": True,
                "error": f"scope query failed: {error}",
            }
        is_gone, failure = listing_verdict(listing, unit)
        if is_gone:
            return {"collected_after_seconds": round(source.now() - started, 2)}
        source.sleep(HOLD_POLL_SECONDS)
    if failure is None:
        return {"unit": unit, "timeout": True}
    return {"unit": unit, "timeout": True, "error": failure}
