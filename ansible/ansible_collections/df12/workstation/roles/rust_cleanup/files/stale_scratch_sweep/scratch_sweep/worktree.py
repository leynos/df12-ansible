"""Decide whether a linked worktree's lock allows its removal.

Only a lock that is known to be absent does.
"""

import os

from .verdicts import Kept, Reason


def keep_locked_worktree(parent: int, name: str) -> None:
    """Raise unless ``.git`` points at a worktree known to be unlocked.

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
    if not target.startswith("/") or _has_lock(target):
        raise Kept(Reason.GIT_LOCKED)


def _has_lock(git_directory: str) -> bool:
    """Report whether a worktree's git directory holds a lock.

    Not finding the lock says something only inside the directory: the
    repository it belongs to may be gone, or on a disk that is not mounted.

    Returns
    -------
    bool
        Whether anything is named ``locked`` there.

    Raises
    ------
    Kept
        If the directory cannot be opened or the name cannot be looked up.
    """
    try:
        held = os.open(git_directory, os.O_PATH | os.O_DIRECTORY)
    except (OSError, ValueError) as error:
        raise Kept(Reason.UNREADABLE) from error
    try:
        os.stat("locked", dir_fd=held, follow_symlinks=False)
    except FileNotFoundError:
        return False
    except OSError as error:
        raise Kept(Reason.UNREADABLE) from error
    finally:
        os.close(held)
    return True
