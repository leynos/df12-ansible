# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Know which handed-over settings name a table Codex ignores.

Codex reads tool-shell variables from ``shell_environment_policy.set`` and warns
about a top-level ``env`` table in its ``config.toml``. The handover planner
knows nothing of Codex, so this adapter tells it which addresses those are.
"""

from __future__ import annotations

import typing as typ
from pathlib import PurePosixPath

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    wrapper_handover as handover,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def ignored_addresses(
    items: cabc.Iterable[handover.Setting | handover.Entry],
) -> frozenset[tuple[str, str]]:
    """Return the addresses that lie in Codex's top-level ``env`` table.

    Parameters
    ----------
    items : Iterable[Setting | Entry]
        Settings to take over, or recorded entries.

    Returns
    -------
    frozenset[tuple[str, str]]
        The path and key of each such item.

    Examples
    --------
    >>> entry = handover.Entry("/h/.codex/config.toml", "toml", "env.A", None, "1")
    >>> ignored_addresses([entry]) == {entry.address}
    True
    """
    return frozenset(
        item.address
        for item in items
        if PurePosixPath(item.path).parts[-2:] == (".codex", "config.toml")
        and item.key.split(".", maxsplit=1)[0] == "env"
    )


def refuse_ignored(settings: cabc.Sequence[handover.Setting]) -> None:
    """Refuse a takeover that would write the table Codex ignores.

    Parameters
    ----------
    settings : Sequence[Setting]
        The settings to take over.

    Raises
    ------
    HandoverError
        If any setting names a key of that table, naming each one.
    """
    ignored = ignored_addresses(settings)
    if ignored:
        named = "; ".join(f"{key} in {path}" for path, key in sorted(ignored))
        msg = (
            f"Codex ignores its top-level env table, so the handover will not "
            f"write {named}; name the key under shell_environment_policy.set"
        )
        raise handover.HandoverError(msg)
