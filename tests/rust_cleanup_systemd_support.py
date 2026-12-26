"""Split a unit's command line the way systemd splits it.

Ordinary pytest must not launch systemd's unit verifier against the host (see
the developers' guide, "Host systemd verifier safety"), so the rules a rendered
path has to survive are restated here: quoting, C-style escapes, ``%``
specifiers and ``$`` substitution. The Molecule scenario checks the same
template against a real service manager.

The parser is stricter than systemd: an unknown escape, a specifier or a
variable is an error, because the role's units rely on none of them.
"""

from __future__ import annotations

import re

_ESCAPES = {
    "\\": "\\",
    '"': '"',
    "'": "'",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "s": " ",
    "t": "\t",
    "v": "\v",
}
# A quoted run, an escape pair or plain text; a word is a run of these.
_PART = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\\.|[^\s"'\\]+"""
_WORD = re.compile(f"(?:{_PART})+")
_LINE = re.compile(rf"\s*(?:(?:{_PART})+(?:\s+|$))*")
_ESCAPE = re.compile(r"\\(.)")
_EXPANSION = re.compile(r"%%|\$\$|%|\$")


def _unescape(match: re.Match[str]) -> str:
    """Return the character one escape stands for.

    Returns
    -------
    str
        The unescaped character.

    Raises
    ------
    ValueError
        systemd knows no such escape.
    """
    if match[1] not in _ESCAPES:
        message = f"unknown escape sequence {match[0]} in: {match.string}"
        raise ValueError(message)
    return _ESCAPES[match[1]]


def _unquote(part: str) -> str:
    """Drop the quotes around one part of a word and undo its escapes.

    Returns
    -------
    str
        The text the part stands for.
    """
    body = part[1:-1] if part[0] in "\"'" else part
    return _ESCAPE.sub(_unescape, body)


def _words(line: str) -> list[str]:
    """Split ``line`` on whitespace, honouring quotes and escapes.

    Returns
    -------
    list[str]
        The words, unquoted.

    Raises
    ------
    ValueError
        A quote is left open or an escape is unknown.
    """
    if not _LINE.fullmatch(line):
        message = f"unbalanced quoting in: {line}"
        raise ValueError(message)
    return [
        "".join(_unquote(part) for part in re.findall(_PART, word))
        for word in _WORD.findall(line)
    ]


def _halve(match: re.Match[str]) -> str:
    """Turn ``%%`` into ``%`` and ``$$`` into ``$``; reject either alone.

    Returns
    -------
    str
        The single character.

    Raises
    ------
    ValueError
        A specifier or variable would be expanded.
    """
    token = match[0]
    if len(token) == 1:
        message = f"unescaped {token} would be expanded: {match.string}"
        raise ValueError(message)
    return token[0]


def command_argvs(unit: str, directive: str) -> list[list[str]]:
    """Return the argument vector of every ``directive`` line in ``unit``.

    Parameters
    ----------
    unit
        Rendered service unit text.
    directive
        ``ExecStart`` or ``ExecStartPre``.

    Returns
    -------
    list[list[str]]
        The arguments of each line, in order, as the service manager would
        pass them.
    """
    prefix = f"{directive}="
    # Only a newline ends a unit line; U+2028 and its like are ordinary text.
    return [
        [
            _EXPANSION.sub(_halve, word)
            for word in _words(line.removeprefix(prefix).removeprefix("-"))
        ]
        for line in unit.split("\n")
        if line.startswith(prefix)
    ]


def command_argv(unit: str, directive: str) -> list[str]:
    """Return the argument vector of the one ``directive`` line in ``unit``.

    Parameters
    ----------
    unit
        Rendered service unit text.
    directive
        ``ExecStart`` or ``ExecStartPre``.

    Returns
    -------
    list[str]
        The arguments as the service manager would pass them.
    """
    (argv,) = command_argvs(unit, directive)
    return argv
