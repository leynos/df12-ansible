"""Measure the engine's memory, a user's inotify watches and the Lody mount.

Each reading is independent and may be unavailable: a stopped engine has no
cgroup, an unreadable ``/proc`` has no watch count, and an absent mount table
says nothing about the mount. An unavailable reading is reported as such so
its gauges are omitted instead of zeroed.
"""

from __future__ import annotations

import pathlib
import pwd
import typing as typ

from . import cgroup_memory, inotify_watches, storage_mount

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .unit_properties import Lifecycle


class Paths(typ.NamedTuple):
    """The kernel interfaces the measurements read, injectable for tests."""

    proc: pathlib.Path = pathlib.Path("/proc")
    cgroup: pathlib.Path = pathlib.Path("/sys/fs/cgroup")
    mountinfo: pathlib.Path = pathlib.Path("/proc/1/mountinfo")


class Targets(typ.NamedTuple):
    """What to measure; ``None`` leaves a measurement out of the run."""

    engine_user: str | None = None
    lody_mount_point: str | None = None


class Readings(typ.NamedTuple):
    """The resource readings of one run; ``None`` means unavailable."""

    memory: cgroup_memory.Memory | None
    inotify: inotify_watches.Reading | None
    is_lody_mounted: bool | None


def lookup_uid(name: str) -> int | None:
    """Resolve an account name to its UID.

    Returns
    -------
    int | None
        The UID, or ``None`` when the account does not exist.
    """
    try:
        return pwd.getpwnam(name).pw_uid
    except KeyError:
        return None


def measure(
    targets: Targets,
    unit: Lifecycle | None,
    paths: Paths,
    clocks: tuple[cabc.Callable[[], float], cabc.Callable[[str], int | None]],
) -> Readings:
    """Take every configured resource reading once.

    Parameters
    ----------
    targets : Targets
        The engine user and the mount point to observe.
    unit : Lifecycle | None
        The engine unit's properties, for its cgroup.
    paths : Paths
        The kernel interfaces to read.
    clocks : tuple[callable, callable]
        A monotonic clock, to bound the watch scan, and the UID lookup.

    Returns
    -------
    Readings
        Each reading, or ``None`` for one that could not be made.
    """
    monotonic, uid_lookup = clocks
    directory = cgroup_memory.resolve(
        paths.cgroup, None if unit is None else unit.control_group
    )
    memory = None if directory is None else cgroup_memory.read(directory)
    uid = None if targets.engine_user is None else uid_lookup(targets.engine_user)
    watches = None if uid is None else inotify_watches.read(paths.proc, uid, monotonic)
    mounted = (
        None
        if targets.lody_mount_point is None
        else storage_mount.read(paths.mountinfo, targets.lody_mount_point)
    )
    return Readings(memory, watches, mounted)
