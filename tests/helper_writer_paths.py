"""Say whether a path with unsettled parts may lie in ``~/.local/bin``.

An unsettled part stands for any text, separators included, so a path is
literal text with gaps in it. It may be a helper's when some text in the gaps
gives ``<home>/.local/bin/<name>``, or that directory, where ``<home>`` is
``~`` or any absolute directory. Two assumptions bound it: no part produces
``..``, so literal text before a part is never climbed out of, and no home lies
in the trees the system keeps to itself (``_NO_HOMES``).
"""

from __future__ import annotations

import functools
import re

# Stands in a masked path for one unsettled part.
ANY = "\0"
# Stand in a helper path's shape for a name, which has no separator in it, and
# for the rest of a home, which may have some.
_NAME = "\1"
_DEEP = "\2"
_QUOTED = r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*\""""
# A ``}}`` inside a string, of either quote, does not end an expression.
EXPRESSION = re.compile(r"\{\{(?:" + _QUOTED + r"""|(?!\}\})[^'"])*\}\}""", re.DOTALL)
# A statement can drop or repeat what it encloses, so all of it is one part.
_STATEMENTS = re.compile(r"\{%.*%\}", re.DOTALL)
_NO_HOMES = tuple(
    f"/{tree}/"
    for tree in [
        "boot",
        "dev",
        "etc",
        "proc",
        "run",
        "sys",
        "tmp",
        "usr",
        "var/cache",
        "var/log",
    ]
)
# A helper itself, or its directory as a destination, under either kind of home.
_SHAPES = tuple(
    home + ending
    for home in ("~", f"/{_DEEP}")
    for ending in ("/.local/bin", "/.local/bin/", f"/.local/bin/{_NAME}")
)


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


def mask(path: str) -> str:
    """Replace each unsettled part of a path with ``ANY``.

    An expression the pattern reads only in part, such as one holding a dict
    literal, leaves a brace pair behind. Everything from the first ``{{`` to
    the last ``}}`` is then one part, which can only report more.

    Parameters
    ----------
    path : str
        The path, expanded.

    Returns
    -------
    str
        The literal text, with ``ANY`` where a part stood.
    """
    stated = _STATEMENTS.sub(ANY, path)
    masked = EXPRESSION.sub(ANY, stated)
    if "{{" not in masked and "}}" not in masked:
        return masked
    start, end = stated.find("{{"), stated.rfind("}}")
    if not 0 <= start < end:
        return masked
    return f"{stated[:start]}{ANY}{stated[end + 2 :]}"


def _overlaps(masked: str, shape: str) -> bool:
    """Return whether some one text fits both the masked path and the shape.

    Parameters
    ----------
    masked : str
        Literal text and ``ANY``.
    shape : str
        Literal text, names and the rest of a home.

    Returns
    -------
    bool
        Whether the two have a text in common.
    """

    @functools.cache
    def match(i: int, j: int) -> bool:
        """Match the rest of the path from ``i`` against the shape from ``j``.

        Returns
        -------
        bool
            Whether the two remainders have a text in common.
        """
        if shape[j : j + 1] == _DEEP:
            return match(i, j + 1) or (i < len(masked) and match(i + 1, j))
        if i == len(masked):
            return j == len(shape)
        if masked[i] == ANY:
            return match(i + 1, j) or (j < len(shape) and match(i, j + 1))
        if j == len(shape):
            return False
        if shape[j] == _NAME:
            # The name takes this character, and may take more.
            return masked[i] != "/" and (match(i + 1, j + 1) or match(i + 1, j))
        return masked[i] == shape[j] and match(i + 1, j + 1)

    return match(0, 0)


def could_reach_helpers(masked: str) -> bool:
    """Return whether some value of the unsettled parts gives a helper path.

    Parameters
    ----------
    masked : str
        A destination as ``mask`` gives it.

    Returns
    -------
    bool
        Whether it may lie in a home's ``.local/bin``, or be that directory.
    """
    # Literal text that names such a tree settles where the path is.
    return not masked.startswith(_NO_HOMES) and any(
        _overlaps(masked, shape) for shape in _SHAPES
    )
