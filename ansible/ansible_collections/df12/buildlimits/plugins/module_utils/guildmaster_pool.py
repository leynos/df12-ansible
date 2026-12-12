# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Observe a guildmaster token pool without taking a token.

Guildmaster exposes no status interface: a read from its device takes a token,
and the daemon logs its capacity once at start-up. These helpers gather what
can be observed safely - the systemd unit's state, the capacity the current
invocation logged, and the processes that hold the token device open - through
a command runner the caller supplies. They never open the device.

The capacity of the running pool is derived from the argument vector of the
unit's main process, which lasts as long as the process does. The start-up
journal line is optional corroboration: a long-running pool's line is rotated
out of the journal, so its absence says nothing.

Both kinds of evidence are bound to one invocation. systemd assigns a new
``InvocationID`` on every start, so the observation reads the unit again after
the journal and process reads: an invocation or main process replaced in
between has left no evidence about the running pool, and what was read is
withheld.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    guildmaster_process,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    QueryError,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.systemd_show import (
    parse_show,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    type CommandRunner = cabc.Callable[[list[str]], tuple[int, str, str]]

SHOW_PROPERTIES = (
    "ActiveState",
    "SubState",
    "Result",
    "ExecMainStatus",
    "MainPID",
    "InvocationID",
)


class PoolObservation(typ.NamedTuple):
    """The invocation-bound evidence from one observation of the unit.

    Attributes
    ----------
    properties : dict[str, str]
        The unit properties read last, from :data:`SHOW_PROPERTIES`. A later
        read is used so that a unit that stops during the observation is not
        reported as active.
    capacity : int | None
        The capacity the observed invocation logged, or ``None`` when it
        logged none or was replaced during the observation. Rotation of the
        journal makes ``None`` normal for a long-running pool.
    invocation_changed : bool
        Whether the unit's ``InvocationID`` differed between the first read
        and the read that followed the journal query.
    argv_capacity : int | None
        The capacity the main process was started with, derived from its
        argument vector, or ``None`` when that could not be established.
    argv_error : str
        Why *argv_capacity* is ``None``, whatever the cause, or an empty
        string when it is not.
    argv : tuple[str, ...]
        The main process's argument vector when it was read, or empty.

    Examples
    --------
    >>> observation = PoolObservation({"ActiveState": "active"}, 2, False)
    >>> observation.capacity
    2
    >>> observation.argv_capacity is None
    True
    """

    properties: dict[str, str]
    capacity: int | None
    invocation_changed: bool
    argv_capacity: int | None = None
    argv_error: str = ""
    argv: tuple[str, ...] = ()


_CAPACITY_LINE = re.compile(r"token pool capacity (\d+)\s*$")


def logged_capacity(journal: str) -> int | None:
    r"""Find the capacity an invocation logged at start-up.

    Parameters
    ----------
    journal : str
        The invocation's journal messages, one per line.

    Returns
    -------
    int | None
        The last logged capacity, or ``None`` when none was logged.

    Examples
    --------
    >>> logged_capacity("started\ntoken pool capacity 2\n")
    2
    >>> logged_capacity("client 7 connected") is None
    True
    """
    capacity = None
    for line in journal.splitlines():
        match = _CAPACITY_LINE.search(line)
        if match:
            capacity = int(match.group(1))
    return capacity


def device_holders(proc_root: Path, device: Path) -> tuple[list[int], bool]:
    """List the processes holding a device open.

    Parameters
    ----------
    proc_root : Path
        The proc file system, normally ``/proc``.
    device : Path
        The device path to look for among open descriptors.

    Returns
    -------
    tuple[list[int], bool]
        Holding process identifiers in ascending order, and whether every
        process's descriptors could be read.
    """
    target = str(device)
    holders: set[int] = set()
    complete = True
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            descriptors = list((entry / "fd").iterdir())
        except PermissionError:
            complete = False
            continue
        except FileNotFoundError:
            continue
        if any(_points_to(fd, target) for fd in descriptors):
            holders.add(int(entry.name))
    return sorted(holders), complete


def _points_to(descriptor: Path, target: str) -> bool:
    """Report whether one descriptor link names the target path.

    Returns
    -------
    bool
        Whether the link resolves to the target; vanished links do not.
    """
    try:
        return str(descriptor.readlink()) == target
    except OSError:
        return False


def unit_properties(
    run: CommandRunner, unit: str, *, after_journal: bool = False
) -> dict[str, str]:
    """Read the unit's state properties.

    Parameters
    ----------
    run : CommandRunner
        Runs one argument vector and returns its return code, standard output
        and standard error.
    unit : str
        The unit to describe.
    after_journal : bool, optional
        Label a failure as the recheck that follows the journal query. The
        recheck fails a different way from the first read, so its diagnostic
        says which read failed.

    Returns
    -------
    dict[str, str]
        The properties in :data:`SHOW_PROPERTIES`.

    Raises
    ------
    QueryError
        If systemd cannot describe the unit.
    """
    argv = ["systemctl", "show", unit, "--property=" + ",".join(SHOW_PROPERTIES)]
    rc, out, err = run(argv)
    if rc != 0:
        stage = " after journal query" if after_journal else ""
        msg = f"systemctl show {unit} failed{stage}: {err.strip()}"
        raise QueryError(msg)
    return parse_show(out)


def invocation_capacity(run: CommandRunner, invocation: str) -> int | None:
    """Read the capacity that one invocation of the daemon logged.

    Parameters
    ----------
    run : CommandRunner
        Runs one argument vector and returns its return code, standard output
        and standard error.
    invocation : str
        The unit's ``InvocationID``; empty when it has never started.

    Returns
    -------
    int | None
        The logged capacity, or ``None`` when the unit has never started or
        its invocation logged none.

    Raises
    ------
    QueryError
        If the journal cannot be read: an unreadable journal is not a
        missing capacity.
    """
    if not invocation:
        return None
    # Only the system journal holds a system unit's messages. Without
    # --system, a caller who can read only its own user journal gets an empty,
    # successful answer instead of a permission failure.
    argv = [
        "journalctl",
        "--system",
        "--no-pager",
        "--output=cat",
        f"_SYSTEMD_INVOCATION_ID={invocation}",
    ]
    rc, out, err = run(argv)
    if rc != 0:
        msg = f"journalctl for invocation {invocation} failed: {err.strip()}"
        raise QueryError(msg)
    return logged_capacity(out)


def read_pool(
    run: CommandRunner, unit: str, proc_root: Path | None = None
) -> PoolObservation:
    """Observe the unit, its main process and the invocation they belong to.

    The unit is read, then its journal and main process, then the unit again.
    Both pieces of evidence are bound to the first read's ``InvocationID``: if
    the recheck names another invocation, or another main process, nothing
    read describes the running pool and it is withheld. The recheck narrows the
    race but cannot remove it, because systemd may still replace the
    invocation after the last read.

    Parameters
    ----------
    run : CommandRunner
        Runs one argument vector and returns its return code, standard output
        and standard error.
    unit : str
        The unit to describe.
    proc_root : Path | None
        The proc file system; ``/proc`` when omitted.

    Returns
    -------
    PoolObservation
        The properties read last, the capacity that invocation logged, the
        capacity its main process was started with, and whether the invocation
        changed during the observation. A unit that has never started is
        described once and reports no capacity.

    Raises
    ------
    QueryError
        If either read of the unit, or the journal, fails.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the query helpers.
    properties = unit_properties(run, unit)
    invocation = properties.get("InvocationID", "")
    if not invocation:
        reason = (
            f"the unit is {properties.get('ActiveState', '')} and reports no "
            "InvocationID"
        )
        return PoolObservation(
            properties=properties,
            capacity=None,
            invocation_changed=False,
            argv_error=reason,
        )
    capacity = invocation_capacity(run, invocation)
    read = guildmaster_process.read_unit_main_process(
        properties, proc_root or Path("/proc")
    )
    latest = unit_properties(run, unit, after_journal=True)
    replacement = latest.get("InvocationID", "")
    if replacement != invocation:
        reason = f"the invocation changed from {invocation} to {replacement}"
        return PoolObservation(
            properties=latest,
            capacity=None,
            invocation_changed=True,
            argv_error=reason,
        )
    evidence = guildmaster_process.attribute_argv(properties, latest, read)
    return PoolObservation(
        properties=latest,
        capacity=capacity,
        invocation_changed=False,
        argv_capacity=evidence.capacity,
        argv_error=evidence.error,
        argv=evidence.argv,
    )
