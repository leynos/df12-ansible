"""Open the directory that holds a candidate."""

import collections.abc as cabc
import contextlib
import os

from .tree import Kept, Reason

_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@contextlib.contextmanager
def held(path: str) -> cabc.Iterator[int]:
    """Yield a descriptor for a directory, refusing one reached through a link.

    Yields
    ------
    int
        The open directory.

    Examples
    --------
    >>> with held("/") as descriptor:
    ...     descriptor > 0
    True
    """
    descriptor = _open_without_links(path)
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _open_without_links(path: str) -> int:
    """Open an absolute path one component at a time, following no link.

    Checking the path first and then opening it would follow a link put in
    between.

    Returns
    -------
    int
        A descriptor for the directory.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    if not path.startswith("/") or os.path.normpath(path) != path:
        raise Kept(Reason.LINKED_PARENT)
    descriptor = os.open("/", _FLAGS)
    for name in filter(None, path.split("/")):
        try:
            child = os.open(name, _FLAGS, dir_fd=descriptor)
        except NotADirectoryError as error:
            raise Kept(Reason.LINKED_PARENT) from error
        except OSError as error:
            raise Kept(Reason.UNREADABLE) from error
        finally:
            os.close(descriptor)
        descriptor = child
    return descriptor
