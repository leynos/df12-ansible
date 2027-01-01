# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Know which handed-over settings name a table Codex ignores.

Codex reads tool-shell variables from ``shell_environment_policy.set`` and warns
about a top-level ``env`` table in its ``config.toml``. The handover planner
knows nothing of Codex, so this adapter tells it which addresses those are.
"""

from __future__ import annotations

import contextlib
import os.path
import typing as typ
from pathlib import PurePosixPath

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    wrapper_handover as handover,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_files import (
    split_key,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _in_ignored_table(item: handover.Setting | handover.Entry) -> bool:
    """Report whether a TOML item of Codex's configuration lies under ``env``.

    The key is split as the writer splits it, so that an escaped spelling of
    the table's name is the same name here. A key with an empty component
    raises the error of :func:`.wrapper_files.split_key`.

    Returns
    -------
    bool
        Whether the item is one Codex ignores.
    """
    named = PurePosixPath(item.path)
    # Only the filesystem can say where a ``..`` after a link leads.
    if ".." in named.parts:
        named = PurePosixPath(os.path.realpath(item.path))
    in_codex = named.parts[-2:] == (".codex", "config.toml")
    return in_codex and item.format == "toml" and split_key(item.key)[0] == "env"


def ignored_addresses(
    items: cabc.Iterable[handover.Setting | handover.Entry],
) -> frozenset[tuple[str, str]]:
    """Return the addresses that lie in Codex's top-level ``env`` table.

    A malformed key is not judged: a record of one, for a file that is gone,
    must not stop a run. Reading an existing file still refuses it.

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
    found = set()
    for item in items:
        with contextlib.suppress(handover.HandoverError):
            if _in_ignored_table(item):
                found.add(item.address)
    return frozenset(found)


def refuse_ignored(settings: cabc.Sequence[handover.Setting]) -> None:
    """Refuse a takeover that would write the table Codex ignores.

    Parameters
    ----------
    settings : Sequence[Setting]
        The settings to take over.

    Raises
    ------
    HandoverError
        If any setting names a key of that table, naming each one, or holds a
        malformed key, since where it would be written cannot be told.
    """
    ignored = {item.address for item in settings if _in_ignored_table(item)}
    if ignored:
        named = "; ".join(f"{key} in {path}" for path, key in sorted(ignored))
        msg = (
            f"Codex ignores its top-level env table, so the handover will not "
            f"write {named}; name the key under shell_environment_policy.set"
        )
        raise handover.HandoverError(msg)
