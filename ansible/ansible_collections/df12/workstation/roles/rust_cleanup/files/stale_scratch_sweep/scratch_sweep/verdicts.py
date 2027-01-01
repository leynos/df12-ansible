"""Why a tree is kept, and the two guarded steps every walk takes."""

import enum
import os

DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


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
        return os.open(name, DIRECTORY, dir_fd=parent)
    except PermissionError as error:
        raise Kept(Reason.UNREADABLE) from error
    except OSError as error:
        raise Kept(Reason.CHANGED) from error
