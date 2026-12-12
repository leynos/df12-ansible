"""Pure mapping transformations shared by configuration domains."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def clean_dict[T](value: cabc.Mapping[str, T]) -> dict[str, T]:
    """Copy a mapping while omitting entries whose values are ``None``.

    Parameters
    ----------
    value : Mapping[str, T]
        Mapping to copy without changing its contents.

    Returns
    -------
    dict[str, T]
        A new dictionary with all non-``None`` entries in their original order.

    Examples
    --------
    >>> clean_dict({"command": "serve", "args": None})
    {'command': 'serve'}
    >>> clean_dict({"enabled": False, "timeout": 0})
    {'enabled': False, 'timeout': 0}
    """
    return {key: item for key, item in value.items() if item is not None}
