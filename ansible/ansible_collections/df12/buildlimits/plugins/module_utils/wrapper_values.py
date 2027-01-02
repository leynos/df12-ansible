# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Judge what a stored value says about the text the handover wrote.

Ansible can turn a text such as ``"True"`` into a boolean on its way into a
file. This module holds that rule: it takes a node :mod:`wrapper_files` read
and the recorded text, and returns the reading the planners take. It does no
I/O.
"""

from __future__ import annotations

import ast
import json
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    wrapper_handover as handover,
)

# A node that is not in the file at all, as against one holding ``null``.
ABSENT: typ.Final = object()


def reading_of(
    node: object, written: str | None, address: tuple[str, str]
) -> handover.Reading:
    """Turn a stored node into a reading, recognizing a converted copy.

    A recorded text that is not a Python literal, such as a path, has no
    converted form: nothing matches it, and that is not an error.

    Parameters
    ----------
    node : object
        What the file holds under the key, or :data:`ABSENT`.
    written : str or None
        The text the handover record says was written to this key, or ``None``
        when there is no record of it.
    address : tuple[str, str]
        The setting's path and key, named in a refusal.

    Returns
    -------
    handover.Reading
        The text the file holds, if any, and the recorded text it holds a
        converted copy of, if it does.

    Raises
    ------
    HandoverError
        If the node is any other value that is neither text nor ``null``.

    Examples
    --------
    >>> reading_of(True, "True", ("/c.json", "env.A")).converted_from
    'True'
    >>> reading_of(None, "/usr/bin/x", ("/c.json", "env.A")).text is None
    True
    """
    nothing = handover.Reading(None, None)
    if node is ABSENT:
        return nothing
    if isinstance(node, str):
        return handover.Reading(node, None)
    if written is not None and _is_converted(node, written):
        return handover.Reading(None, written)
    if node is None:
        return nothing
    path, key = address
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
