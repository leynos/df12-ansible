"""Path patterns for the public-boundary guard's manifest and path lists.

A list file holds one pattern per line. Blank lines and lines starting with
``#`` are ignored. Every pattern is matched against the whole repository-relative
path, anchored at the repository root:

``*``
    any run of characters except ``/`` (dotfiles included, unlike a shell).
``?``
    one character except ``/``.
``**``
    any run of characters including ``/``; ``**/`` also matches no directory.
trailing ``/``
    shorthand for ``<directory>/**``: everything beneath that directory.

This is deliberately smaller than ``.gitignore``. There is no negation, so a
path's class never depends on the order of lines, and there is no
unanchored matching, so a pattern cannot reach a file it does not name.
"""

from __future__ import annotations

import dataclasses as dc
import re
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "ListLine",
    "PathPattern",
    "compile_glob",
    "list_lines",
    "matches_any",
    "parse_path_list",
]


@dc.dataclass(frozen=True, slots=True)
class PathPattern:
    """One path pattern: its source text and compiled expression."""

    text: str
    regex: re.Pattern[str]

    def matches(self, path: str) -> bool:
        """Test *path* against this pattern.

        Returns
        -------
        bool
            Whether the whole path matches.
        """
        return self.regex.fullmatch(path) is not None


@dc.dataclass(frozen=True, slots=True)
class ListLine:
    """One non-blank line of a list file.

    ``text`` holds the trimmed content of a data line; for a comment line it
    is empty and ``comment`` holds the trimmed comment, ``#`` included.
    """

    number: int
    text: str
    comment: str


def list_lines(text: str) -> cabc.Iterator[ListLine]:
    r"""Split a list file into its non-blank lines, separating comments from data.

    Parameters
    ----------
    text : str
        The file's content.

    Yields
    ------
    ListLine
        One entry per non-blank line, with its one-based line number.

    Examples
    --------
    >>> [(i.number, i.text, i.comment) for i in list_lines("# c\n\nx\n")]
    [(1, '', '# c'), (3, 'x', '')]
    """
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if line.startswith("#"):
            yield ListLine(number, "", line)
        elif line:
            yield ListLine(number, line, "")


def compile_glob(glob: str) -> re.Pattern[str]:
    """Compile *glob* to an anchored regular expression.

    Parameters
    ----------
    glob : str
        A pattern in the syntax described in this module's docstring.

    Returns
    -------
    re.Pattern[str]
        An expression to be used with ``fullmatch``.

    Examples
    --------
    >>> bool(compile_glob("docs/*.md").fullmatch("docs/guide.md"))
    True
    >>> bool(compile_glob("docs/*.md").fullmatch("docs/a/guide.md"))
    False
    """
    text = glob.lstrip("/")
    if text.endswith("/"):
        text += "**"
    parts: list[str] = []
    position = 0
    while position < len(text):
        if text.startswith("**/", position):
            parts.append("(?:.*/)?")
            position += 3
        elif text.startswith("**", position):
            parts.append(".*")
            position += 2
        elif text[position] == "*":
            parts.append("[^/]*")
            position += 1
        elif text[position] == "?":
            parts.append("[^/]")
            position += 1
        else:
            parts.append(re.escape(text[position]))
            position += 1
    return re.compile("".join(parts), re.DOTALL)


def parse_path_list(text: str) -> tuple[PathPattern, ...]:
    r"""Parse a list file into its patterns.

    Parameters
    ----------
    text : str
        The file's content.

    Returns
    -------
    tuple[PathPattern, ...]
        One pattern per non-comment line, in file order.

    Raises
    ------
    ValueError
        If a line starts with ``!``, because negation is not supported.

    Examples
    --------
    >>> [p.text for p in parse_path_list("# note\na.txt\n\nb/\n")]
    ['a.txt', 'b/']
    """
    patterns: list[PathPattern] = []
    for item in list_lines(text):
        if not item.text:
            continue
        if item.text.startswith("!"):
            message = f"line {item.number}: negation is not supported ({item.text!r})"
            raise ValueError(message)
        patterns.append(PathPattern(item.text, compile_glob(item.text)))
    return tuple(patterns)


def matches_any(path: str, patterns: cabc.Iterable[PathPattern]) -> bool:
    """Test *path* against several patterns.

    Returns
    -------
    bool
        Whether at least one pattern matches.
    """
    return any(pattern.matches(path) for pattern in patterns)
