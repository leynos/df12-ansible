# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Read managed settings and keep the handover record.

Reading uses only the standard library's TOML and JSON parsers, because this
module never writes a configuration file: the caller's structured-file
modules do. The record is the one file it owns, written atomically and
readable only by its owner.
"""

from __future__ import annotations

import ast
import dataclasses as dc
import json
import os
import tomllib
import typing as typ
from pathlib import Path

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    wrapper_handover as handover,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def split_key(key: str) -> list[str]:
    r"""Split a dot-separated key path, keeping escaped dots literal.

    Parameters
    ----------
    key : str
        The key path.

    Returns
    -------
    list[str]
        The path's components.

    Raises
    ------
    HandoverError
        If a component is empty.

    Examples
    --------
    >>> split_key("env.RUSTC_WRAPPER")
    ['env', 'RUSTC_WRAPPER']
    >>> split_key(r"a\.b.c")
    ['a.b', 'c']
    """
    parts = [""]
    for char, is_escaped in _characters(key):
        if char == "." and not is_escaped:
            parts.append("")
        else:
            parts[-1] += char
    if not all(parts):
        msg = f"key {key!r} has an empty component"
        raise handover.HandoverError(msg)
    return parts


def _characters(key: str) -> cabc.Iterator[tuple[str, bool]]:
    """Yield each character of a key path and whether a backslash escaped it.

    Yields
    ------
    tuple[str, bool]
        The character and whether it was escaped.
    """
    chars = iter(key)
    for char in chars:
        if char == "\\":
            # A trailing backslash stands for itself.
            yield next(chars, "\\"), True
        else:
            yield char, False


_ABSENT: typ.Final = object()


def read_current(
    path: str, format_: str, key: str, written: str | None
) -> handover.Reading:
    """Read one setting, recognizing a converted copy of the text written to it.

    Ansible can turn a text such as ``"True"`` into a boolean on its way into a
    file. A value that is exactly what its conversion makes of *written* is
    reported as such a copy. The file is only read.

    Parameters
    ----------
    path : str
        The configuration file.
    format_ : str
        ``toml`` or ``json``.
    key : str
        The key path.
    written : str or None
        The text the handover record says was written to this key, or ``None``
        when there is no record of it.

    Returns
    -------
    handover.Reading
        The text the file holds, if any, and the recorded text it holds a
        converted copy of, if it does.

    Raises
    ------
    HandoverError
        If the file cannot be parsed or the key holds anything else that is
        not a string.
    """
    nothing = handover.Reading(None, None)
    raw = _read_bytes(path)
    if raw is None:
        return nothing
    node = _lookup(_parse(path, format_, raw), split_key(key))
    if node is _ABSENT:
        return nothing
    if isinstance(node, str):
        return handover.Reading(node, None)
    if written is not None and _is_converted(node, written):
        return handover.Reading(None, written)
    if node is None:
        return nothing
    msg = f"{key} in {path} is not a string"
    raise handover.HandoverError(msg)


def _is_converted(value: object, written: str) -> bool:
    """Decide whether *value* is what Ansible's conversion makes of *written*.

    Returns
    -------
    bool
        Whether *written* is a literal of exactly this value and type.
    """
    try:
        # As a file holds it: a tuple, for one, is written as an array.
        converted = json.loads(json.dumps(ast.literal_eval(written)))
        return _identical(converted, value)
    except (MemoryError, RecursionError, SyntaxError, TypeError, ValueError):
        return False


def _identical(left: object, right: object) -> bool:
    """Compare two values by exact type and value, ignoring mapping key order.

    Returns
    -------
    bool
        Whether they match at every depth. ``True`` is not ``1``, and ``45.0``
        is not ``45``.
    """
    if type(left) is not type(right):
        return False
    match left, right:
        case dict(), dict():
            return left.keys() == right.keys() and all(
                _identical(item, right[key]) for key, item in left.items()
            )
        case list(), list():
            return len(left) == len(right) and all(map(_identical, left, right))
        case _:
            return left == right


def _read_bytes(path: str) -> bytes | None:
    """Read a configuration file, or return ``None`` when it does not exist.

    Returns
    -------
    bytes | None
        The file's bytes.

    Raises
    ------
    HandoverError
        If the file exists but cannot be read.
    """
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        msg = f"cannot read {path}: {error}"
        raise handover.HandoverError(msg) from error


def _lookup(document: object, parts: list[str]) -> object:
    """Follow a key path through nested tables.

    Returns
    -------
    object
        The value at the path, or ``_ABSENT`` when any step is missing.
    """
    node = document
    for part in parts:
        if not isinstance(node, dict):
            return _ABSENT
        node = node.get(part, _ABSENT)
    return node


def _parse(path: str, format_: str, raw: bytes) -> object:
    """Parse a configuration file's bytes.

    Returns
    -------
    object
        The parsed document; an empty file is an empty document.

    Raises
    ------
    HandoverError
        If the format is unknown or the content does not parse.
    """
    if not raw.strip():
        return {}
    try:
        if format_ == "toml":
            return tomllib.loads(raw.decode("utf-8"))
        if format_ == "json":
            return json.loads(raw)
    except (UnicodeDecodeError, ValueError) as error:
        msg = f"cannot parse {path} as {format_}: {error}"
        raise handover.HandoverError(msg) from error
    msg = f"unknown format {format_!r}; expected one of {', '.join(handover.FORMATS)}"
    raise handover.HandoverError(msg)


def load_record(path: str) -> list[handover.Entry]:
    """Load the takeover record.

    Parameters
    ----------
    path : str
        The record file.

    Returns
    -------
    list[Entry]
        The recorded entries; empty when there is no record.

    Raises
    ------
    HandoverError
        If the record is unreadable or of another version.
    """
    document = _read_record(path)
    if document is None:
        return []
    if document.get("version") != handover.RECORD_VERSION:
        msg = f"the handover record {path} has an unsupported format"
        raise handover.HandoverError(msg)
    try:
        return [handover.Entry(**entry) for entry in document["entries"]]
    except (KeyError, TypeError) as error:
        msg = f"the handover record {path} is malformed: {error}"
        raise handover.HandoverError(msg) from error


def _read_record(path: str) -> dict[str, typ.Any] | None:
    """Read the record's JSON object, or ``None`` when there is no record.

    Returns
    -------
    dict[str, Any] | None
        The decoded object.

    Raises
    ------
    HandoverError
        If the record cannot be read or is not a JSON object.
    """
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        msg = f"cannot read the handover record {path}: {error}"
        raise handover.HandoverError(msg) from error
    if not isinstance(document, dict):
        msg = f"the handover record {path} has an unsupported format"
        raise handover.HandoverError(msg)
    return document


def save_record(path: str, entries: cabc.Sequence[handover.Entry]) -> None:
    """Write the takeover record atomically, readable only by its owner.

    Parameters
    ----------
    path : str
        The record file; its directory is created if needed.
    entries : Sequence[handover.Entry]
        The entries to record.
    """
    record = Path(path)
    record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    document = {
        "version": handover.RECORD_VERSION,
        "entries": [dc.asdict(entry) for entry in entries],
    }
    temporary = record.with_name(f"{record.name}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(document, handle, indent=2, sort_keys=True)
        handle.write("\n")
    temporary.replace(record)
