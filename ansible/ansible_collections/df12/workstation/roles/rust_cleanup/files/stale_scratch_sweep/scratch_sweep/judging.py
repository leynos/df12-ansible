"""One candidate: judged, checked again, set aside, and why it was kept."""

import collections.abc as cabc
import dataclasses as dc
import os
import time

from . import directory
from .activity import Snapshot
from .measure import measure
from .quarantine import Record, rename_exclusive
from .tree import Inventory, Rules, inspect, is_reserved
from .verdicts import Kept, Reason


@dc.dataclass(frozen=True, slots=True)
class Candidate:
    """A directory that may be removed, and how idle it must be.

    Attributes
    ----------
    path : str
        The directory.
    idle_seconds : float
        How long nothing in it may have been modified.
    empty_seconds : float or None
        The same for a directory with no entries; ``None`` uses
        ``idle_seconds``.
    remove_git : bool
        Whether a tree holding ``.git`` may be removed.

    Examples
    --------
    >>> Candidate("/tmp/a", 60).remove_git
    False
    """

    path: str
    idle_seconds: float
    empty_seconds: float | None = None
    remove_git: bool = False


@dc.dataclass(frozen=True, slots=True)
class Policy:
    """The time and the account that trees are judged against.

    Examples
    --------
    >>> Policy(clock=lambda: 0.0, uid=1000).clock()
    0.0
    """

    clock: cabc.Callable[[], float] = time.time
    uid: int = dc.field(default_factory=os.getuid)


@dc.dataclass(slots=True)
class Entry:
    """A candidate judged removable and what its walk found."""

    candidate: Candidate
    inventory: Inventory


def require_unused(path: str, inventory: Inventory, activity: Snapshot) -> None:
    """Raise if the tree has come into use.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    if activity.names(path) or activity.mounted(path):
        raise Kept(Reason.REFERENCED)
    if any(activity.holds((inventory.top[0], i)) for i in inventory.entries):
        raise Kept(Reason.IN_USE)


def moved_aside(parent: int, record: Record, changed: int) -> bool:
    """Rename the inspected tree, unless it is no longer what was inspected.

    Something else may have taken its name, or its own metadata may have
    changed since it was read: ``changed`` is its change time in nanoseconds
    then. The second walk cannot see that, because the rename moves the change
    time, so this is the last look before the rename.

    Returns
    -------
    bool
        Whether the tree now has its quarantine name.
    """
    try:
        # A path descriptor: nothing is opened for reading or writing.
        held = os.open(record.original, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
    except OSError:
        return False
    try:
        status = os.fstat(held)
    finally:
        os.close(held)
    if (status.st_dev, status.st_ino) != (record.device, record.inode):
        return False
    if status.st_ctime_ns != changed:
        return False
    try:
        rename_exclusive(parent, record.original, record.moved)
    except OSError:
        return False
    return True


def unchanged(
    entry: Entry, activity: Snapshot, moved: str, policy: Policy
) -> Inventory:
    """Inspect a renamed tree again and require what was found before.

    Returns
    -------
    Inventory
        What both walks found.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    if activity.names(entry.candidate.path):
        raise Kept(Reason.REFERENCED)
    current = judge(entry.candidate, activity, policy, moved=moved)
    if current != entry.inventory:
        raise Kept(Reason.CHANGED)
    return current


def judge(
    candidate: Candidate,
    activity: Snapshot,
    policy: Policy,
    *,
    moved: str | None = None,
) -> Inventory:
    """Inspect a candidate where it now is, raising if it must be kept.

    Returns
    -------
    Inventory
        What the walk found.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    parent_path, name = os.path.split(candidate.path)
    if is_reserved(name):
        raise Kept(Reason.RESERVED)
    path = f"{parent_path}/{moved or name}"
    with directory.held(parent_path) as parent:
        idle = candidate.idle_seconds
        if candidate.empty_seconds is not None and _is_empty(parent, moved or name):
            idle = candidate.empty_seconds
        rules = Rules(
            uid=policy.uid,
            newest_allowed=policy.clock() - idle,
            remove_git=candidate.remove_git,
            renamed=moved is not None,
        )
        return inspect(parent, path, rules, activity)


def _is_empty(parent: int, name: str) -> bool:
    """Report whether a directory has no entries.

    Returns
    -------
    bool
        ``False`` also when it cannot be opened.
    """
    try:
        descriptor = os.open(
            name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
        )
    except OSError:
        return False
    try:
        return next(os.scandir(descriptor), None) is None
    finally:
        os.close(descriptor)


def why_kept(error: Kept | OSError) -> str:
    """Say why a tree was kept.

    Returns
    -------
    str
        The reason.
    """
    return error.reason if isinstance(error, Kept) else failed(error)


def failed(error: OSError) -> str:
    """Describe an error that keeps a tree.

    Returns
    -------
    str
        The reason.
    """
    return f"{Reason.ERROR}: {error.strerror or type(error).__name__}"


def size_of(path: str) -> tuple[int, bool]:
    """Measure a tree that is being kept.

    Returns
    -------
    tuple
        Bytes allocated, and whether the whole tree could be measured.
    """
    parent_path, name = os.path.split(path)
    try:
        with directory.held(parent_path) as parent:
            return measure(parent, name)
    except (Kept, OSError):
        return 0, False
