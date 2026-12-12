#!/usr/bin/env python3
"""Ask Ansible's loader which copy of the connection plugin it would load.

A collection is installed into a directory rather than into a distribution, so
a copy of a plugin on the collection path proves only that the fast path was
*available* somewhere. Which copy would actually be *used* is the loader's own
answer, and a recorded version is provenance for the plugin a run executed only
when that answer names the copy the version was read from. This module is that
answer: the question put to Ansible's loader, and the command that puts the
process into a state where the question is about the toolchain under study.

Answering a question and changing the process are separate acts here. Asking
the loader which copy it would use is a query, so
:func:`loader_resolves_plugin` configures nothing and leaves the process as it
found it. Configuring the loader is not, so it is a command of its own the
caller performs deliberately, and :func:`configure_loader` is the only place in
this module — and the only place in the collection-provenance modules — that
changes loader state. A probe that configured the loader while appearing to ask
it a question would be a query with a side effect, and a caller could not tell
from the call whether the toolchain it had configured would survive it.

The question has three answers, and the middle one is not a finding. ``True``
means the loader places the plugin at the copy the version was read from;
``False`` means the loader was asked and answered otherwise — it resolved to
another searched copy, or to none at all; and ``None`` means the question could
not be put: an unavailable ``ansible-core``, no configured finder to resolve
against, a loader that raised, or an answer that could not be compared.
Collapsing ``None`` into ``False`` would turn a question nobody asked into a
finding about the plugin.

Both paths are resolved before they are compared, since a relative root and an
absolute answer can name one copy, and a lexical test would read that
agreement as a mismatch. Resolution does not require the file to exist, so an
absent copy is still compared rather than raising.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "LOADED_PLUGIN",
    "configure_loader",
    "loader_resolves_plugin",
]

# The plugin as Ansible's loader names it. The collection's own name is not
# enough: a connection plugin is addressed by its collection-qualified name in
# the `namespace.collection.plugin` form the loader resolves.
LOADED_PLUGIN: typ.Final = "containers.podman.podman"


def _resolved(context: object) -> Path | None:
    """Return the path a load context resolved to, when it reported one.

    Returns
    -------
    Path | None
        The resolved plugin path, or ``None`` when the context carries no path,
        which is how an unresolved plugin is reported.
    """
    resolved = getattr(context, "plugin_resolved_path", None)
    return Path(resolved) if isinstance(resolved, str) and resolved else None


def _placed_at(candidate: Path, expected: Path) -> bool:
    """Whether the loader placed the plugin where the version was read.

    Returns
    -------
    bool
        ``True`` when the two paths name the same file. Both are resolved
        first, because either may be relative while the other is absolute and a
        lexical comparison would read one copy as two. Resolution does not
        require the file to exist, so an absent copy is still compared rather
        than raising.
    """
    return candidate.resolve() == expected.resolve()


def configure_loader(roots: cabc.Sequence[Path]) -> None:
    """Configure Ansible's process-wide loader with the roots it must search.

    This is a command, not a query: it changes the process rather than
    answering anything about it, and it is the only place in this module that
    touches loader state. It is kept apart from the probe for that reason, so a
    caller performs it deliberately and the probe beside it stays a query.
    Configuring the loader is what the collection path means; asking the loader
    what it would resolve is the probe's question, and the two are answered
    separately by :func:`loader_resolves_plugin`.

    Parameters
    ----------
    roots
        Every root the version was read from, in resolution order. All of them
        are passed rather than the recorded copy alone, because that whole
        sequence is the collection path this run resolves against; narrowing it
        would answer about a toolchain nobody executed.
    """
    try:
        from ansible.plugins import loader as ansible_loader
        from ansible.utils.collection_loader import AnsibleCollectionConfig
    except ImportError:
        return
    try:
        # The finder is process-wide and can only be configured once, so a
        # caller that has already configured it keeps its own roots: overriding
        # them here would answer about a different toolchain than the one being
        # recorded.
        # `collection_finder` is a property on the metaclass, so it is readable
        # only as a class attribute and the type checker cannot see it here.
        if not AnsibleCollectionConfig.collection_finder:  # ty: ignore[unresolved-attribute]
            ansible_loader.init_plugin_loader(
                prefix_collections_path=[str(root) for root in roots]
            )
    except Exception:  # ruff: ignore[blind-except] - any loader failure is unanswerable.
        return


def loader_resolves_plugin(expected: Path) -> bool | None:
    """Ask Ansible's own loader which copy of the connection plugin it would use.

    The question is put to whatever loader configuration this process holds, so
    it is a query and stays one: it configures nothing. A caller that needs the
    toolchain it is recording to be the one asked calls
    :func:`configure_loader` first; without that the loader answers from
    whatever, if anything, the process already had.

    Parameters
    ----------
    expected
        The connection plugin's path beneath the root that supplied the
        recorded version — the copy the version is meant to be evidence about.

    Returns
    -------
    bool | None
        ``True`` when the loader places the plugin at `expected`, ``False`` when
        it was asked and answered otherwise — a resolution to another searched
        copy, or to none at all — and ``None`` when the question could not be
        put, which is an unavailable ``ansible-core``, no configured finder for
        the loader to resolve against, a loader that raised, or an answer that
        could not be compared. A loader that ran and placed the plugin nowhere
        has answered, so it is ``False`` rather than ``None``.
    """
    try:
        from ansible.plugins import loader as ansible_loader
        from ansible.utils.collection_loader import AnsibleCollectionConfig
    except ImportError:
        return None
    try:
        # `collection_finder` is a property on the metaclass, so it is readable
        # only as a class attribute and the type checker cannot see it here.
        if not AnsibleCollectionConfig.collection_finder:  # ty: ignore[unresolved-attribute]
            # There is no configured finder to ask, so the question cannot be
            # put at all. Answering `False` would record a finding the loader
            # never made.
            return None
        context = ansible_loader.connection_loader.find_plugin_with_context(
            LOADED_PLUGIN
        )
    except Exception:  # ruff: ignore[blind-except] - any loader failure is unanswerable.
        return None
    candidate = _resolved(context)
    if candidate is None:
        return False
    try:
        return _placed_at(candidate, expected)
    except OSError:
        # A path that cannot be resolved cannot be compared, and saying so is
        # not the same as saying the loader placed the plugin elsewhere.
        return None
