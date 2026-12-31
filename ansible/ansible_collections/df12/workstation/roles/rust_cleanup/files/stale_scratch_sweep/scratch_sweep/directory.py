"""Open the directory that holds a candidate."""

import collections.abc as cabc
import contextlib
import os

from .tree import Kept, Reason


@contextlib.contextmanager
def held(path: str) -> cabc.Iterator[int]:
    """Yield a descriptor for a directory, refusing one reached through a link.

    Yields
    ------
    int
        The open directory.

    Raises
    ------
    Kept
        If any component is a link, or the directory cannot be opened.

    Examples
    --------
    >>> with held("/") as descriptor:
    ...     descriptor > 0
    True
    """
    if os.path.realpath(path) != path:
        raise Kept(Reason.LINKED_PARENT)
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise Kept(Reason.UNREADABLE) from error
    try:
        yield descriptor
    finally:
        os.close(descriptor)
