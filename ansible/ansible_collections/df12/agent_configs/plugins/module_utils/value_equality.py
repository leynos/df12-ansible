"""Tell whether two configuration values would be written the same way.

Python holds ``1 == True == 1.0``, but a JSON or TOML file does not, so a
writer that compares with ``==`` leaves the wrong type in place for ever.
"""

from __future__ import annotations

from collections import abc as cabc

# ``bool`` comes first because it is also an ``int``.
_KINDS = (bool, int, float)


def same_value(current: object, desired: object) -> bool:
    """Report whether *current* already is *desired*, type included.

    Parameters
    ----------
    current : object
        Value read from the file.
    desired : object
        Value asked for.

    Returns
    -------
    bool
        Whether they are equal, and equal in type at every depth of a list or
        mapping.

    Examples
    --------
    >>> same_value({"a": [1]}, {"a": [True]})
    False
    """
    current = _plain(current)
    match current, desired:
        case cabc.Mapping(), cabc.Mapping():
            return current.keys() == desired.keys() and all(
                same_value(value, desired[key]) for key, value in current.items()
            )
        case list(), list():
            return len(current) == len(desired) and all(
                map(same_value, current, desired)
            )
        case _:
            return _kind(current) is _kind(desired) and current == desired


def holds(parent: cabc.Mapping[str, object], key: str, desired: object) -> bool:
    """Report whether *key* already holds *desired*, type included.

    Parameters
    ----------
    parent : Mapping[str, object]
        Object or table read from the file.
    key : str
        Key being managed.
    desired : object
        Value asked for.

    Returns
    -------
    bool
        Whether there is nothing to write.
    """
    return key in parent and same_value(parent[key], desired)


def _plain(value: object) -> object:
    """Return a ``tomlkit`` item as the value it holds.

    A boolean inside a ``tomlkit`` array is an item that is not a ``bool``.

    Returns
    -------
    object
        The plain value.
    """
    unwrap = getattr(value, "unwrap", None)
    return unwrap() if callable(unwrap) else value


def _kind(value: object) -> type | None:
    """Return the number type of *value*.

    Returns
    -------
    type or None
        ``bool``, ``int`` or ``float``; ``None`` for anything else.
    """
    return next((kind for kind in _KINDS if isinstance(value, kind)), None)
