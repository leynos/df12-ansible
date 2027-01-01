"""Inspect one candidate tree without following links or crossing mounts.

The walk goes from directory descriptor to directory descriptor, so no entry
is reached through a path that someone else could redirect. Any doubt about
any entry keeps the whole tree.
"""

import contextlib
import dataclasses as dc
import enum
import os
import re
import stat

from .activity import Snapshot

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# Directories that belong to the system or to a running session, whatever
# their age.
_RESERVED = re.compile(
    r"systemd-private-.*|\.(X11|ICE|XIM|font|Test)-unix|tmux-\d+|ssh-.*"
    r"|snap-private-tmp|lost\+found|\.sweeping-.*"
)


_BARE = {"HEAD": False, "objects": True, "refs": True}
_MEASURE_DEPTH = 100


class Reason(enum.StrEnum):
    """Why a tree was kept.

    Examples
    --------
    >>> str(Reason.GIT)
    'git'
    """

    CHANGED = "changed"
    CHANGED_DURING_REMOVAL = "changed-during-removal"
    FOREIGN_OWNER = "foreign-owner"
    GIT = "git"
    GIT_LOCKED = "git-locked"
    IN_USE = "in-use"
    LINKED_PARENT = "linked-parent"
    MOUNT = "mount"
    NOT_A_DIRECTORY = "not-a-directory"
    RECENT = "recent"
    REFERENCED = "referenced"
    RESERVED = "reserved"
    SPECIAL_FILE = "special-file"
    TOO_DEEP = "too-deep"
    TOO_LARGE = "too-large"
    UNKNOWN_MOUNT = "unknown-mount"
    UNREADABLE = "unreadable"
    DEFERRED = "deferred"
    ERROR = "error"


class Kept(Exception):  # ruff: ignore[error-suffix-on-exception-name] - a verdict, not an error
    """The tree must stay."""

    def __init__(self, reason: Reason) -> None:
        """Record why the tree stays."""
        super().__init__(reason)
        self.reason = reason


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
    resuming : bool
        Ignore the times of directories, which an interrupted removal changed.
        A file whose change time it moved, by unlinking another link to it,
        still counts as recent: the tree is then restored, not finished.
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
    resuming: bool = False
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
    size: int = 0
    mount: int = 0


def mount_id(descriptor: int) -> int:
    """Return the identifier of the mount a descriptor was opened on.

    It differs across a bind mount even when the device does not.

    Returns
    -------
    int
        The mount identifier.

    Raises
    ------
    Kept
        If the kernel does not report one.

    Examples
    --------
    >>> fd = os.open("/", os.O_RDONLY)
    >>> mount_id(fd) > 0
    True
    >>> os.close(fd)
    """
    with open(f"/proc/self/fdinfo/{descriptor}", encoding="ascii") as info:  # ruff: ignore[builtin-open] - a fixed procfs path
        for line in info:
            if line.startswith("mnt_id:"):
                return int(line.split()[1])
    raise Kept(Reason.UNKNOWN_MOUNT)


def open_directory(name: str, parent: int) -> int:
    """Open a child directory, refusing links.

    Returns
    -------
    int
        A descriptor for the directory.

    Raises
    ------
    Kept
        If it cannot be opened as a real directory.

    Examples
    --------
    >>> root = os.open("/", os.O_RDONLY)
    >>> os.close(open_directory("proc", root))
    >>> os.close(root)
    """
    try:
        return os.open(name, _DIRECTORY, dir_fd=parent)
    except PermissionError as error:
        raise Kept(Reason.UNREADABLE) from error
    except OSError as error:
        raise Kept(Reason.CHANGED) from error


class _Walk:
    """One pass over one candidate."""

    def __init__(self, rules: Rules, activity: Snapshot, mount: int) -> None:
        """Start an empty inventory on the given mount."""
        self.rules = rules
        self.activity = activity
        self.found = Inventory(top=(0, 0), mount=mount)
        self.names = 0

    def note(
        self, status: os.stat_result, *, recent_counts: bool, renamed: bool = False
    ) -> None:
        """Record one entry, or raise because it protects the tree.

        Raises
        ------
        Kept
            If the tree must stay.
        """
        is_directory = stat.S_ISDIR(status.st_mode)
        # Counted per name: hard links share one inventory entry.
        self.names += 1
        if self.names > self.rules.max_entries:
            raise Kept(Reason.TOO_LARGE)
        if status.st_uid != self.rules.uid:
            raise Kept(Reason.FOREIGN_OWNER)
        kind = stat.S_IFMT(status.st_mode)
        if kind not in {stat.S_IFDIR, stat.S_IFREG, stat.S_IFLNK}:
            raise Kept(Reason.SPECIAL_FILE)
        changed = status.st_mtime if renamed else last_changed(status)
        if recent_counts and changed > self.rules.newest_allowed:
            raise Kept(Reason.RECENT)
        if self.activity.holds((status.st_dev, status.st_ino)):
            raise Kept(Reason.IN_USE)
        if status.st_ino not in self.found.entries:
            self.found.size += status.st_blocks * 512
        self.found.entries[status.st_ino] = None if is_directory else status.st_mtime_ns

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
        self.note(status, recent_counts=not (self.rules.resuming and is_directory))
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
    walk.note(status, recent_counts=not rules.resuming, renamed=rules.renamed)
    descriptor = open_directory(name, parent)
    try:
        walk.directory(descriptor, 1)
    finally:
        os.close(descriptor)
    return walk.found


def measure(parent: int, name: str, max_entries: int = 1_000_000) -> int:
    """Return the bytes a tree occupies, following no link.

    For reporting what a protection holds back: whatever cannot be read is left
    out, and the walk stops at ``max_entries``.

    Returns
    -------
    int
        Bytes allocated, counting each inode once.

    Examples
    --------
    >>> fd = os.open("/", os.O_RDONLY)
    >>> measure(fd, "no-such-entry")
    0
    >>> os.close(fd)
    """
    sizes: dict[int, int] = {}
    try:
        status = os.stat(name, dir_fd=parent, follow_symlinks=False)
        sizes[status.st_ino] = status.st_blocks * 512
        top = os.open(name, _DIRECTORY, dir_fd=parent)
    except OSError:
        return sum(sizes.values())
    try:
        _Measure(status.st_dev, sizes, max_entries).below(top, _MEASURE_DEPTH)
    finally:
        os.close(top)
    return sum(sizes.values())


@dc.dataclass(slots=True)
class _Measure:
    """What :func:`measure` carries down a tree."""

    device: int
    sizes: dict[int, int]
    max_entries: int

    def below(self, descriptor: int, depth: int) -> None:
        """Add what an open directory holds."""
        with contextlib.suppress(OSError), os.scandir(descriptor) as entries:
            for found in entries:
                if len(self.sizes) >= self.max_entries:
                    return
                status = found.stat(follow_symlinks=False)
                if status.st_dev != self.device:
                    continue
                self.sizes[status.st_ino] = status.st_blocks * 512
                # Depth bounds both the recursion and the open descriptors.
                if stat.S_ISDIR(status.st_mode) and depth:
                    with contextlib.suppress(OSError):
                        child = os.open(found.name, _DIRECTORY, dir_fd=descriptor)
                        try:
                            self.below(child, depth - 1)
                        finally:
                            os.close(child)
