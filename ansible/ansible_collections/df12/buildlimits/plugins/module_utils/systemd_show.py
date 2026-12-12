# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Read the properties ``systemctl show`` prints.

Both collection modules ask systemd to describe a unit and then read the
``KEY=VALUE`` lines it prints. The parser lives here so the two cannot disagree
about a value that carries an ``=`` or about what counts as a number.
"""

from __future__ import annotations


def parse_show(text: str) -> dict[str, str]:
    r"""Parse ``systemctl show`` output into a property mapping.

    Parameters
    ----------
    text : str
        ``KEY=VALUE`` lines.

    Returns
    -------
    dict[str, str]
        The properties; values keep any ``=`` after the first.

    Examples
    --------
    >>> parse_show("ActiveState=active\nMainPID=42\n")
    {'ActiveState': 'active', 'MainPID': '42'}
    """
    properties: dict[str, str] = {}
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            properties[key] = value
    return properties


def optional_int(value: str | None) -> int | None:
    """Convert a property to an integer, or ``None`` when it is not one.

    Parameters
    ----------
    value : str | None
        The property's text.

    Returns
    -------
    int | None
        The integer, or ``None`` for an empty, unsigned or non-decimal value.

    Examples
    --------
    >>> optional_int("2"), optional_int(""), optional_int(None)
    (2, None, None)
    >>> optional_int("--1"), optional_int("\u00b2")
    (None, None)
    """
    if value is None:
        return None
    text = value.strip()
    digits = text.removeprefix("-")
    if not digits.isdecimal():
        return None
    return int(text)
