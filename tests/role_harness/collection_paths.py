"""Resolve the collection roots a harness run searches.

The harness replaces Ansible's collection search path, so this module owns the
two things that must survive that replacement: the configured root for the role
under test, and the roots Ansible would otherwise fall back on for a role's
declared collection dependencies.
"""

from __future__ import annotations

import os
import pathlib

# Collection roots Ansible falls back on, after the caller's own path. These
# are the two roots Ansible installs into by default, spelled the way Ansible
# spells them: the user-scope root is `.ansible`, not `ansible`, so the two do
# not share a suffix and cannot be derived from one another. Only roles that
# declare a dependency in their `meta/main.yml` may reach them, so they widen
# what a fixture role can resolve without binding production collections into
# the fixtures. A caller that points HOME elsewhere has no user-scope root;
# the role must then supply everything it needs itself.
COLLECTION_FALLBACK_ROOTS = (
    pathlib.Path.home() / ".ansible/collections",
    pathlib.Path("/usr/share/ansible/collections"),
)


def collection_search_path(collections_path: pathlib.Path) -> str:
    """Join *collections_path* with the roots Ansible falls back on.

    Parameters
    ----------
    collections_path
        Configured collection root placed ahead of the fallback roots, so the
        role under test wins over a same-named collection elsewhere.

    Returns
    -------
    str
        Ready for ``ANSIBLE_COLLECTIONS_PATH``, which is directory-separated:
        ``os.pathsep`` even where a PATH-style separator would be a colon.
    """
    entries = (collections_path, *COLLECTION_FALLBACK_ROOTS)
    return os.pathsep.join(str(entry) for entry in entries)
