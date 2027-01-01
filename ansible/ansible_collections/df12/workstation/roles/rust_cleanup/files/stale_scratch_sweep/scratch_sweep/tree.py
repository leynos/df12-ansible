"""Inspect one candidate tree without following links or crossing mounts.

The walk goes from directory descriptor to directory descriptor, so no entry
is reached through a path that someone else could redirect. Any doubt about
any entry keeps the whole tree.
"""

import dataclasses as dc
import os
import re
import stat

from .activity import Snapshot
from .verdicts import Kept, Reason, mount_id, open_directory

# Directories that belong to the system or to a running session, whatever
# their age.
_RESERVED = re.compile(
    r"systemd-private-.*|\.(X11|ICE|XIM|font|Test)-unix|tmux-\d+|ssh-.*"
    r"|snap-private-tmp|lost\+found|\.sweeping-.*"
)


_BARE = {"HEAD": False, "objects": True, "refs": True}


@dc.dataclass(frozen=True, slots=True)
class Rules:
    """When a tree counts as idle and what protects it.

    Attributes
    ----------
    uid : int
        The only owner an entry may have.
    newest_allowed : float
        A tree holding anything modified after this time is kept.
    remove_git : bool
        Whether a tree holding ``.git`` may be removed. A locked linked
        worktree is kept even then.
    max_depth, max_entries : int
        Bounds on the walk; a larger tree is kept.
    renamed : bool
        Ignore the change time of the tree itself, which the rename moved.

    Examples
    --------
    >>> Rules(uid=1000, newest_allowed=0.0).remove_git
    False
    """

    uid: int
    newest_allowed: float
    remove_git: bool = False
    max_depth: int = 100
    max_entries: int = 1_000_000
    renamed: bool = False


def last_changed(status: os.stat_result) -> float:
    """Return when an entry was last written, moved in or altered.

    Unpacking an archive or copying with ``cp -a`` keeps old modification
    times; the change time cannot be set, so it shows that the entry is new.

    Returns
    -------
    float
        The later of the modification and change times.

    Examples
    --------
    >>> status = os.stat("/")
    >>> last_changed(status) >= status.st_mtime
    True
    """
    return max(status.st_mtime, status.st_ctime)


@dc.dataclass(frozen=True, slots=True)
class Facts:
    """What was read about one entry: all that is needed to decide on it.

    Attributes
    ----------
    kind : int
        The file type, as ``stat.S_IFMT`` gives it.
    owner : int
        The user ID that owns the entry.
    changed : float
        When it was last changed, as the age rule counts it.
    identity : tuple of int
        ``(device, inode)``.
    links : int
        The number of names the file has.
    blocks : int
        Blocks of 512 bytes allocated to it.

    Examples
    --------
    >>> Facts(stat.S_IFREG, 1000, 0.0, (1, 2), 1, 8).owner
    1000
    """

    kind: int
    owner: int
    changed: float
    identity: tuple[int, int]
    links: int
    blocks: int


def facts_of(status: os.stat_result, *, renamed: bool) -> Facts:
    """Translate what the filesystem says into :class:`Facts`.

    ``renamed`` leaves the change time out, for the top directory of a tree
    that the sweep has itself renamed.

    Returns
    -------
    Facts
        The values the decision takes.

    Examples
    --------
    >>> facts_of(os.stat("/"), renamed=False).kind == stat.S_IFDIR
    True
    """
    return Facts(
        kind=stat.S_IFMT(status.st_mode),
        owner=status.st_uid,
        changed=status.st_mtime if renamed else last_changed(status),
        identity=(status.st_dev, status.st_ino),
        links=status.st_nlink,
        blocks=status.st_blocks,
    )


def protects(facts: Facts, rules: Rules, *, in_use: bool) -> Reason | None:
    """Say why an entry keeps its tree, if it does.

    Nothing is read here: the answer follows from the arguments.

    Returns
    -------
    Reason or None
        The first reason that applies.

    Examples
    --------
    >>> facts = Facts(stat.S_IFREG, 1000, 5.0, (1, 2), 1, 8)
    >>> protects(facts, Rules(uid=1000, newest_allowed=4.0), in_use=False)
    <Reason.RECENT: 'recent'>
    """
    if facts.owner != rules.uid:
        return Reason.FOREIGN_OWNER
    if facts.kind not in {stat.S_IFDIR, stat.S_IFREG, stat.S_IFLNK}:
        return Reason.SPECIAL_FILE
    if facts.changed > rules.newest_allowed:
        return Reason.RECENT
    return Reason.IN_USE if in_use else None


@dc.dataclass(slots=True)
class Inventory:
    """What a walk found in an eligible tree.

    Attributes
    ----------
    top : tuple of int
        ``(device, inode)`` of the candidate itself.
    entries : dict
        Modification time of every entry, keyed by inode number; ``None`` for
        directories, whose time changes as entries are removed.
    changed : dict
        Change time of every file. Unlinking one name of a file moves it for
        the others; the removal records the new one.
    top_changed : int
        Change time of the candidate itself, in nanoseconds, as first read. It
        is checked once more before the rename, which then moves it, so it
        takes no part in comparing two walks.
    size : int
        Bytes allocated, counting each inode once.
    mount : int
        Identifier of the mount the whole tree is on.

    Examples
    --------
    >>> Inventory(top=(1, 2)).size
    0
    """

    top: tuple[int, int]
    entries: dict[int, int | None] = dc.field(default_factory=dict)
    changed: dict[int, int] = dc.field(default_factory=dict)
    top_changed: int = dc.field(default=0, compare=False)
    size: int = 0
    mount: int = 0


class _Walk:
    """One pass over one candidate."""

    def __init__(self, rules: Rules, activity: Snapshot, mount: int) -> None:
        """Start an empty inventory on the given mount."""
        self.rules = rules
        self.activity = activity
        self.found = Inventory(top=(0, 0), mount=mount)
        self.names = 0

    def note(self, status: os.stat_result, *, renamed: bool = False) -> None:
        """Record one entry, or raise because it protects the tree.

        Raises
        ------
        Kept
            If the tree must stay.
        """
        # Counted per name: hard links share one inventory entry.
        self.names += 1
        if self.names > self.rules.max_entries:
            raise Kept(Reason.TOO_LARGE)
        facts = facts_of(status, renamed=renamed)
        in_use = self.activity.holds(facts.identity)
        if reason := protects(facts, self.rules, in_use=in_use):
            raise Kept(reason)
        is_directory = facts.kind == stat.S_IFDIR
        if status.st_ino not in self.found.entries:
            self.found.size += facts.blocks * 512
        self.found.entries[status.st_ino] = None if is_directory else status.st_mtime_ns
        if not is_directory:
            self.found.changed[status.st_ino] = status.st_ctime_ns

    def directory(self, descriptor: int, depth: int) -> None:
        """Walk the entries of an open directory.

        Raises
        ------
        Kept
            If the tree must stay.
        """
        if depth > self.rules.max_depth:
            raise Kept(Reason.TOO_DEEP)
        if mount_id(descriptor) != self.found.mount:
            raise Kept(Reason.MOUNT)
        # The three names that make a bare repository, and whether each is a
        # directory.
        marks: dict[str, bool] = {}
        try:
            # Read one at a time, so a huge directory meets the bound before
            # its names are all in memory.
            with os.scandir(descriptor) as entries:
                for found in entries:
                    if found.name in _BARE:
                        marks[found.name] = found.is_dir(follow_symlinks=False)
                    self.entry(descriptor, found.name, depth)
        except PermissionError as error:
            raise Kept(Reason.UNREADABLE) from error
        except FileNotFoundError as error:
            raise Kept(Reason.CHANGED) from error
        if marks == _BARE and not self.rules.remove_git:
            raise Kept(Reason.GIT)

    def entry(self, parent: int, name: str, depth: int) -> None:
        """Walk one entry of a directory.

        Raises
        ------
        Kept
            If the tree must stay.
        """
        status = os.stat(name, dir_fd=parent, follow_symlinks=False)
        is_directory = stat.S_ISDIR(status.st_mode)
        if name == ".git" and not self.rules.remove_git:
            raise Kept(Reason.GIT)
        self.note(status)
        if name == ".git" and stat.S_ISREG(status.st_mode):
            _keep_locked_worktree(parent, name)
        if not is_directory:
            return
        child = open_directory(name, parent)
        try:
            self.directory(child, depth + 1)
        finally:
            os.close(child)


def _keep_locked_worktree(parent: int, name: str) -> None:
    """Raise if ``.git`` points at a locked worktree.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
    with os.fdopen(descriptor, "rb") as pointer:
        text = os.fsdecode(pointer.read(4096))
    target = text.removeprefix("gitdir:").strip()
    # A relative pointer is not resolved: keeping the tree is the safe reading.
    if not target.startswith("/") or os.path.exists(f"{target}/locked"):  # ruff: ignore[os-path-exists] - a plain string path
        raise Kept(Reason.GIT_LOCKED)


def is_reserved(name: str) -> bool:
    """Report whether a name belongs to the system or to the sweep itself.

    Returns
    -------
    bool
        Whether the name is reserved.

    Examples
    --------
    >>> is_reserved("systemd-private-abc"), is_reserved("build")
    (True, False)
    """
    return _RESERVED.fullmatch(name) is not None


def inspect(
    parent: int,
    path: str,
    rules: Rules,
    activity: Snapshot,
) -> Inventory:
    """Return the inventory of an idle tree, or raise :class:`Kept`.

    Parameters
    ----------
    parent : int
        Descriptor of the directory holding the candidate.
    path : str
        The candidate's path; its last component is opened beneath ``parent``.
    rules : Rules
        When the tree counts as idle.
    activity : Snapshot
        What processes, locks and mounts hold.

    Returns
    -------
    Inventory
        Every entry of the tree.

    Raises
    ------
    Kept
        If anything about the tree protects it.

    Examples
    --------
    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as root:
    ...     os.mkdir(f"{root}/idle")
    ...     fd = os.open(root, os.O_RDONLY)
    ...     rules = Rules(uid=os.getuid(), newest_allowed=float("inf"))
    ...     inspect(fd, f"{root}/idle", rules, Snapshot()).size >= 0
    ...     os.close(fd)
    True
    """
    name = os.path.basename(path)  # ruff: ignore[os-path-basename] - paths stay strings
    if activity.mounted(path):
        raise Kept(Reason.MOUNT)
    if activity.names(path):
        raise Kept(Reason.REFERENCED)
    try:
        status = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError as error:
        raise Kept(Reason.CHANGED) from error
    if not stat.S_ISDIR(status.st_mode):
        raise Kept(Reason.NOT_A_DIRECTORY)
    walk = _Walk(rules, activity, mount_id(parent))
    walk.found.top = (status.st_dev, status.st_ino)
    walk.found.top_changed = status.st_ctime_ns
    walk.note(status, renamed=rules.renamed)
    descriptor = open_directory(name, parent)
    try:
        walk.directory(descriptor, 1)
    finally:
        os.close(descriptor)
    return walk.found
