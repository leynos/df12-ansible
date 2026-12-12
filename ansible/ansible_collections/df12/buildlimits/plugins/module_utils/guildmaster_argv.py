# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Derive a guildmaster pool's capacity from the argument vector it runs with.

The packaged daemon takes its capacity from ``--tokens`` (the downstream
``0001-add-tokens-option.patch`` in leynos/guildmaster-rpm) and exits with
status 2 before it creates the pool when that value is not a positive decimal
integer that fits in an ``unsigned long long``. A process that is running
therefore holds the value its argument vector names, and that vector, unlike
the start-up journal line, lasts as long as the process does.

The patch hands ``--tokens`` to libfuse's ``fuse_opt_parse`` with the templates
``--tokens %s`` and ``--tokens=%s``. This module reproduces the forms the role
can meet and fails closed on every other one, rather than guess how libfuse
would have read it.
"""

from __future__ import annotations

import re
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# `strtoull` returns this for an out-of-range value, and the patch rejects it.
MAX_CAPACITY = 2**64 - 1

_OPTION = "--tokens"
_DECIMAL = re.compile(r"[0-9]+")


class ArgvError(ValueError):
    """The argument vector does not establish a capacity the daemon accepted."""


def _is_in_range(digits: str) -> bool:
    """Report whether a zero-stripped digit string is within 1..MAX_CAPACITY.

    Returns
    -------
    bool
        Whether the daemon's `strtoull` would accept it as non-zero and in range.
    """
    if not digits or len(digits) > len(str(MAX_CAPACITY)):
        return False
    return int(digits) <= MAX_CAPACITY


def _parse_value(text: str) -> int:
    """Read one ``--tokens`` value as the patched daemon's parser does.

    Returns
    -------
    int
        The positive capacity the daemon would have selected.

    Raises
    ------
    ArgvError
        If the daemon would have rejected *text* and exited with status 2.
    """
    # `re.fullmatch` on ASCII digits mirrors `isdigit` on the first character
    # followed by `strtoull(..., 10)` consuming the whole string: no sign,
    # whitespace, prefix or trailing text, and no Unicode digits.
    if not _DECIMAL.fullmatch(text):
        msg = f"--tokens value {text!r} is not a plain positive decimal integer"
        raise ArgvError(msg)
    # Leading zeros are accepted by `strtoull`, and the length guard keeps an
    # absurdly long run of digits from reaching `int`, which refuses more than
    # a few thousand of them.
    digits = text.lstrip("0")
    if not _is_in_range(digits):
        msg = f"--tokens value {text[:40]!r} is outside 1..{MAX_CAPACITY}"
        raise ArgvError(msg)
    return int(digits)


def _tokens_values(options: cabc.Sequence[str]) -> cabc.Iterator[str]:
    """Yield each ``--tokens`` value in order of appearance.

    Yields
    ------
    str
        The raw value of one ``--tokens`` option.

    Raises
    ------
    ArgvError
        If an option's form is not one the role or the daemon documents.
    """
    position = 0
    while position < len(options):
        argument = options[position]
        position += 1
        if argument == _OPTION:
            if position == len(options):
                msg = "--tokens is the last argument and has no value"
                raise ArgvError(msg)
            yield options[position]
            position += 1
        elif argument.startswith(f"{_OPTION}="):
            yield argument.removeprefix(f"{_OPTION}=")
        elif argument.startswith(_OPTION):
            # libfuse accepts `--tokens5` as a value, but nothing writes it.
            msg = f"unrecognized option form {argument!r}"
            raise ArgvError(msg)


def capacity_from_argv(argv: cabc.Sequence[str]) -> int:
    """Derive the capacity a running daemon was started with.

    Parameters
    ----------
    argv : Sequence[str]
        The process's argument vector, program name first.

    Returns
    -------
    int
        The capacity of the last ``--tokens`` option, which the daemon honours
        when the option repeats. Both ``--tokens N`` and ``--tokens=N`` count.

    Raises
    ------
    ArgvError
        If no ``--tokens`` option is present (the daemon then sizes its pool
        from the online processor count at start, which cannot be recovered
        later), if its last value is not one the daemon accepts, or if the
        vector holds an argument whose libfuse handling this module does not
        model: ``--`` and ``-o`` in either its separate or attached form.

    Examples
    --------
    >>> capacity_from_argv(["/usr/bin/guildmaster", "--tokens=4"])
    4
    >>> capacity_from_argv(["guildmaster", "-f", "--tokens", "6"])
    6
    >>> capacity_from_argv(["guildmaster", "--tokens=5", "--tokens", "7"])
    7
    """
    options = list(argv[1:])
    # libfuse reads `-o` with a separate or attached value (`-ofoo`) as an
    # option group whose members are matched against the same templates.
    unmodelled = next(
        (arg for arg in options if arg == "--" or arg.startswith("-o")), None
    )
    if unmodelled is not None:
        msg = f"argument {unmodelled!r} changes how libfuse reads options"
        raise ArgvError(msg)
    # libfuse stores each occurrence and the daemon parses only the last, so an
    # earlier malformed value does not stop it from starting.
    values = list(_tokens_values(options))
    if not values:
        msg = (
            "no --tokens option: the daemon sized its pool from the online "
            "processor count at start"
        )
        raise ArgvError(msg)
    return _parse_value(values[-1])
