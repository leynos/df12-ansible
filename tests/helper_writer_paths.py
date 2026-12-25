"""Say whether a path with an unsettled part may lie in ``~/.local/bin``."""

from __future__ import annotations

import re

# A part the scan could not settle; it may stand for any text.
_UNSETTLED = re.compile(r"\{\{.*?\}\}")
# A directory in which an unsettled last part could name what is missing.
_HOMES = re.compile(r"~|/root|/home/[^/]+|.*/\.local")
_HELPER_DIRECTORY = "/.local/bin"


def is_unsettled(path: str) -> bool:
    """Return whether an expanded path still holds a part the scan cannot read.

    Parameters
    ----------
    path : str
        The path, expanded.

    Returns
    -------
    bool
        Whether it holds an expression or a statement.
    """
    return "{{" in path or "{%" in path


def could_reach_helpers(destination: str) -> bool:
    """Return whether an unsettled destination may lie in ``~/.local/bin``.

    A temporary directory and a literal directory that is no home are
    provably elsewhere: an unsettled last part names a file there.

    Parameters
    ----------
    destination : str
        The destination, expanded, with no literal ``/.local/bin/``.

    Returns
    -------
    bool
        Whether some value of the unsettled parts could lead there.
    """
    if destination.startswith("<temporary:") or not is_unsettled(destination):
        return False
    # A statement can drop or repeat the text around it.
    if "{%" in destination:
        return True
    parent, _, name = destination.rpartition("/")
    if is_unsettled(name) and _HOMES.fullmatch(parent):
        return True
    # The directory can end as wanted if the text after its last unsettled
    # part does not contradict that.
    *unsettled, tail = _UNSETTLED.split(parent)
    return bool(unsettled) and (
        _HELPER_DIRECTORY.endswith(tail) or tail.endswith(_HELPER_DIRECTORY)
    )
