"""Deny-list patterns, the allowlist and the violation finder.

The deny-list is a text file of regular expressions, one per line. A comment
of the form ``# class: <name>`` labels every pattern below it until the next
such comment; other comments and blank lines are ignored. Findings and
summaries report the label, never the pattern, so that a log does not repeat
the private identifiers the list exists to keep out.

The allowlist is a TOML file in the style of ``ambrleaks.toml`` but narrower:
each ``[[allow]]`` table names one path pattern and one class, with a
mandatory non-empty ``reason``.
"""

from __future__ import annotations

import dataclasses as dc
import re
import tomllib
import typing as typ

from public_boundary_globs import PathPattern, compile_glob, list_lines

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "AllowEntry",
    "DenyPattern",
    "Violation",
    "find_violations",
    "parse_allowlist",
    "parse_denylist",
]

UNCLASSIFIED: typ.Final = "unclassified"
_CLASS_COMMENT: typ.Final = re.compile(r"#\s*class:\s*(?P<label>\S.*?)\s*$")


@dc.dataclass(frozen=True, slots=True)
class DenyPattern:
    """A deny-list expression and the class it reports under."""

    label: str
    regex: re.Pattern[str]


@dc.dataclass(frozen=True, slots=True)
class AllowEntry:
    """An exception: one class excused on the paths one pattern covers."""

    path: PathPattern
    label: str
    reason: str


@dc.dataclass(frozen=True, order=True, slots=True)
class Violation:
    """One finding: a deny-list class matched at a line of a public-bound file.

    Line ``0`` means the match is in the path itself. ``matched`` holds the
    matching text for local display; reports omit it unless asked.
    """

    path: str
    line: int
    label: str
    matched: str = dc.field(compare=False, default="")


def parse_denylist(text: str) -> tuple[DenyPattern, ...]:
    r"""Parse a deny-list file into labelled patterns.

    Parameters
    ----------
    text : str
        The file's content.

    Returns
    -------
    tuple[DenyPattern, ...]
        One entry per pattern line, in file order.

    Raises
    ------
    ValueError
        If a pattern is not a valid regular expression; the message names the
        line but does not repeat the pattern.

    Examples
    --------
    >>> [(p.label, p.regex.pattern) for p in parse_denylist("# class: x\nabc\n")]
    [('x', 'abc')]
    """
    label = UNCLASSIFIED
    patterns: list[DenyPattern] = []
    for item in list_lines(text):
        if not item.text:
            declared = _CLASS_COMMENT.match(item.comment)
            label = declared["label"] if declared else label
            continue
        try:
            patterns.append(DenyPattern(label, re.compile(item.text)))
        except re.error as error:
            message = f"line {item.number}: invalid regular expression ({error.msg})"
            raise ValueError(message) from error
    return tuple(patterns)


def _required_text(table: cabc.Mapping[str, object], key: str, index: int) -> str:
    """Read a non-blank string field of an ``[[allow]]`` table.

    Returns
    -------
    str
        The trimmed value.

    Raises
    ------
    ValueError
        If the field is missing, not a string, or blank.
    """
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        message = f"allow entry {index}: {key!r} must be a non-empty string"
        raise ValueError(message)
    return value.strip()


def parse_allowlist(text: str) -> tuple[AllowEntry, ...]:
    """Parse the allowlist TOML into entries.

    Parameters
    ----------
    text : str
        The file's content; an empty file means no exceptions.

    Returns
    -------
    tuple[AllowEntry, ...]
        One entry per ``[[allow]]`` table.

    Raises
    ------
    ValueError
        If the TOML is malformed or an entry lacks a ``path``, ``class`` or a
        non-empty ``reason``.

    Examples
    --------
    >>> parse_allowlist("")
    ()
    """
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        message = f"invalid TOML ({error})"
        raise ValueError(message) from error
    entries: list[AllowEntry] = []
    for index, table in enumerate(document.get("allow", []), start=1):
        glob = _required_text(table, "path", index)
        label = _required_text(table, "class", index)
        reason = _required_text(table, "reason", index)
        entries.append(AllowEntry(PathPattern(glob, compile_glob(glob)), label, reason))
    return tuple(entries)


def _is_allowed(path: str, label: str, allowlist: cabc.Iterable[AllowEntry]) -> bool:
    """Test whether an entry excuses *label* on *path*.

    Returns
    -------
    bool
        Whether any entry covers both.
    """
    return any(entry.label == label and entry.path.matches(path) for entry in allowlist)


def _line_matches(
    path: str, line: int, text: str, patterns: cabc.Iterable[DenyPattern]
) -> cabc.Iterator[Violation]:
    """Find the classes that match *text*.

    Yields
    ------
    Violation
        One per distinct class, naming the first match.
    """
    seen: set[str] = set()
    for pattern in patterns:
        found = pattern.regex.search(text)
        if found and pattern.label not in seen:
            seen.add(pattern.label)
            yield Violation(path, line, pattern.label, found.group(0))


def find_violations(
    files: cabc.Mapping[str, str | None],
    patterns: cabc.Sequence[DenyPattern],
    allowlist: cabc.Sequence[AllowEntry],
) -> list[Violation]:
    r"""Return every deny-list match in *files* that the allowlist does not excuse.

    The caller passes only the public-bound files: this function does not
    decide scope. Each path is scanned as line ``0``, then each line of the
    content. A file whose content is ``None`` (binary or unreadable) has its
    path scanned and nothing else.

    Parameters
    ----------
    files : Mapping[str, str | None]
        Repository-relative path to decoded content, or ``None``.
    patterns : Sequence[DenyPattern]
        The labelled deny-list.
    allowlist : Sequence[AllowEntry]
        Exceptions, each excusing one class on the paths it matches.

    Returns
    -------
    list[Violation]
        Findings ordered by path, line and class, one per class per line.

    Examples
    --------
    >>> deny = parse_denylist("# class: secret\nxyzzy\n")
    >>> find_violations({"a.txt": "ok\nxyzzy\n"}, deny, ())[0].line
    2
    """
    found: list[Violation] = []
    for path, content in files.items():
        found.extend(_line_matches(path, 0, path, patterns))
        lines = () if content is None else content.split("\n")
        for number, text in enumerate(lines, start=1):
            found.extend(_line_matches(path, number, text, patterns))
    return sorted(v for v in found if not _is_allowed(v.path, v.label, allowlist))
