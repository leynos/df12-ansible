#!/usr/bin/env python3
"""Record which installed collection an Ansible plugin would be loaded from.

A collection is installed into a directory rather than into a distribution, so
its version cannot be read the way a package's is: it comes from the collection
path the recipe declares, in the order a scenario resolves it.

Two facts about the connection plugin are recorded, and the distinction is the
whole point of this module. A copy on the collection path carrying the plugin
proves the fast path was *available* somewhere; only the loader's own resolution
proves which copy would be *used*, and therefore whether the recorded version
describes the plugin that ran. Reporting only the first would let a version be
read as provenance it does not establish. The second is asked of Ansible's
loader by :mod:`molecule_plugin_provenance`, which owns the question and the
one command that configures the loader to answer it; this module walks the
collection path and compares what it finds there with that answer.

Answering a question and changing the process are separate acts. Asking the
loader which copy it would use is a query, so the read here is one too: it
reads the collection path, reports what it found, and leaves the process as it
found it. Configuring the loader is not a query, so the caller performs it
deliberately and this module never does it.

A question that could not be put — including one asked before the loader was
configured — is reported as ``None``, distinct from ``False``: the latter is
the loader's own answer that the plugin is not the recorded copy, whether
because it resolved elsewhere or because it resolved nowhere. Collapsing them
would turn a question nobody asked into a finding.
"""

from __future__ import annotations

import json
import os
import stat
import typing as typ
from pathlib import Path

# `configure_loader` and `LOADED_PLUGIN` are re-exported so a caller keeps
# importing the collection's provenance from the module that records it,
# while the loader machinery they belong to lives in one place of its own.
from molecule_plugin_provenance import (
    LOADED_PLUGIN,
    configure_loader,
    loader_resolves_plugin,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "COLLECTIONS_DIRECTORY",
    "COLLECTIONS_PATH_ENV",
    "COLLECTION_NAME",
    "COLLECTION_NAMESPACE",
    "CONNECTION_PLUGIN",
    "LOADED_PLUGIN",
    "RECORDED_COLLECTIONS",
    "CollectionRecord",
    "CollectionRecordError",
    "collection_roots",
    "configure_loader",
    "read_collection",
    "read_collection_version",
]

COLLECTIONS_PATH_ENV: typ.Final = "ANSIBLE_COLLECTIONS_PATH"
# Only these installed collections belong in the retained comparison record.
RECORDED_COLLECTIONS: typ.Final = (
    "ansible.posix",
    "community.general",
    "containers.podman",
)
# The collection the connection plugin belongs to, and the path to that plugin
# inside it. Both halves are recorded: a version says which release is
# installed, and the plugin's presence says whether this run could have used
# the fast path the version is said to carry.
COLLECTION_NAMESPACE: typ.Final = "containers"
COLLECTION_NAME: typ.Final = "podman"
CONNECTION_PLUGIN: typ.Final = "plugins/connection/podman.py"
# The directory name every Ansible collection lives under.
COLLECTIONS_DIRECTORY: typ.Final = "ansible_collections"
# The recipe collection path, in the order a scenario resolves it: the in-tree
# root first, then the Galaxy roots the job installed into. Declared exactly as
# the recipe and the Makefile declare it, since an entry may name either an
# `ansible_collections` directory or the directory holding one.
DEFAULT_COLLECTION_ROOTS: typ.Final = (
    "ansible/ansible_collections",
    "~/.ansible/collections",
    "/usr/share/ansible/collections",
)


class CollectionRecordError(RuntimeError):
    """The installed collection could not be read, so a comparison cannot rest on it."""


def collection_roots(environment: cabc.Mapping[str, str]) -> list[Path]:
    """Return the candidate collection roots, in resolution order.

    Parameters
    ----------
    environment
        The process environment, read for the recipe collection path.

    Returns
    -------
    list[Path]
        Each entry of `ANSIBLE_COLLECTIONS_PATH` when it is set, and the
        recipe path this repository documents otherwise, each normalised to
        the directory that holds the namespace directories. An entry may name
        either an ``ansible_collections`` directory itself or the directory
        containing one, so an entry that does not end in the collection
        directory has it appended rather than searched at the wrong depth.
    """
    declared = environment.get(COLLECTIONS_PATH_ENV, "").strip()
    entries = declared.split(os.pathsep) if declared else list(DEFAULT_COLLECTION_ROOTS)
    roots: list[Path] = []
    for entry in entries:
        if not entry.strip():
            continue
        path = Path(entry).expanduser()
        roots.append(
            path if path.name == COLLECTIONS_DIRECTORY else path / COLLECTIONS_DIRECTORY
        )
    return roots


def _manifest(root: Path, namespace: str, name: str) -> Path:
    """Return where an installed collection's manifest would sit under a root.

    Returns
    -------
    Path
        The candidate path. It is not checked for existence: the caller walks
        roots in resolution order, so an absent manifest means the search
        continues rather than fails.
    """
    return root / namespace / name / "MANIFEST.json"


def _is_regular_file(path: Path) -> bool:
    """Whether `path` is a regular file, with any other failure raised.

    ``Path.is_file`` is not used: it answers ``False`` for every ``OSError``,
    so a copy this process is not permitted to examine would read as an absent
    collection and the record would claim a version it never read.

    Parameters
    ----------
    path
        The file to examine.

    Returns
    -------
    bool
        ``True`` for a regular file, ``False`` when nothing is there. A path
        that could not be examined raises through `_stat_mode`.
    """
    mode = _stat_mode(path)
    return mode is not None and stat.S_ISREG(mode)


def _stat_mode(path: Path) -> int | None:
    """Read the file mode of `path`, treating only absence as ``None``.

    Returns
    -------
    int | None
        The ``st_mode`` of the path, or ``None`` when nothing is there.

    Raises
    ------
    CollectionRecordError
        When the path could not be examined at all.
    """
    try:
        return path.stat().st_mode
    except FileNotFoundError:
        return None
    except OSError as failure:
        message = f"{path} could not be examined"
        raise CollectionRecordError(message) from failure


def _is_directory(path: Path) -> bool:
    """Whether `path` is a directory, with any failure other than absence raised.

    Returns
    -------
    bool
        ``True`` for a directory, ``False`` when nothing is there. A path that
        could not be examined raises through `_stat_mode`.
    """
    mode = _stat_mode(path)
    return mode is not None and stat.S_ISDIR(mode)


@typ.final
class CollectionRecord(typ.NamedTuple):
    """One installed collection, as this record retains it.

    Attributes
    ----------
    version
        The version the collection's own manifest declares.
    source_index
        Which entry of the collection path held it, counted from zero. Only the
        position is kept: the entry itself is a home or system directory.
    has_connection_plugin
        Whether that copy ships the connection plugin whose mount behaviour is
        under investigation. This is availability, not provenance: it says a
        copy on the path could be used, not which one would be.
    loaded_plugin_from_recorded_collection
        Whether Ansible's loader resolves the connection plugin to the copy this
        record's version describes. This is the provenance the version figure
        needs to mean anything, because a resolution elsewhere — or nowhere —
        would make the recorded version that of a plugin this run never loaded.
        ``None`` when the loader could not be asked at all, or when the answer
        could not be compared with the copy.
    """

    version: str
    source_index: int
    has_connection_plugin: bool
    loaded_plugin_from_recorded_collection: bool | None


def _manifest_version_value(document: object) -> object:
    """Extract the unvalidated version field from one decoded manifest.

    Returns
    -------
    object
        The raw version value, or ``None`` when the manifest shape has no value.
    """
    if not isinstance(document, dict):
        return None
    info = document.get("collection_info")
    if not isinstance(info, dict):
        return None
    return info.get("version")


def _manifest_version(manifest: Path, namespace: str, name: str) -> str:
    """Read the version one collection manifest declares.

    Parameters
    ----------
    manifest
        The manifest file to read.
    namespace
        The collection's namespace, for error messages.
    name
        The collection's name, for error messages.

    Returns
    -------
    str
        The declared version.

    Raises
    ------
    CollectionRecordError
        When the manifest cannot be read, is not JSON, or declares an empty or
        non-string version. Each makes every later comparison meaningless, so
        none is recorded as an absence.
    """
    try:
        document = json.loads(manifest.read_text(encoding="utf-8"))
    except OSError as failure:
        message = f"{namespace}.{name} manifest could not be read"
        raise CollectionRecordError(message) from failure
    except ValueError as failure:
        message = f"{namespace}.{name} manifest is not JSON"
        raise CollectionRecordError(message) from failure
    version = _manifest_version_value(document)
    if not isinstance(version, str) or not version:
        message = f"{namespace}.{name} manifest declares no version"
        raise CollectionRecordError(message)
    return version


def read_collection(
    roots: cabc.Sequence[Path], namespace: str, name: str
) -> CollectionRecord:
    """Read the installed version and plugin provenance of one collection.

    Parameters
    ----------
    roots
        The collection roots to search, in resolution order.
    namespace
        The collection's namespace, such as ``containers``.
    name
        The collection's name, such as ``podman``.

    Returns
    -------
    CollectionRecord
        The version the first root that holds the collection declares, whether
        that copy ships the connection plugin, and whether the loader resolves
        the plugin back to that same copy. The root itself is not retained; only
        its position in the search is. The read is a query: it configures
        nothing, so the loader is asked against the configuration the process
        already holds, and a caller that needs its own roots searched calls
        :func:`molecule_plugin_provenance.configure_loader` first.

    Raises
    ------
    CollectionRecordError
        When no root holds the collection, or the copy found declares no version
        or cannot be read. Each makes every later comparison meaningless, so
        none is recorded as an absence — nor is a copy this process is not
        permitted to examine.
    """
    for index, root in enumerate(roots):
        manifest = _manifest(root, namespace, name)
        if not _is_regular_file(manifest):
            continue
        version = _manifest_version(manifest, namespace, name)
        # Asking the loader is the query here; configuring it is not, and would
        # be a side effect a read must not carry. The provenance is therefore
        # whatever the loader answers for this process, which is only this
        # run's toolchain when the step configured it first.
        return CollectionRecord(
            version=version,
            source_index=index,
            has_connection_plugin=_is_regular_file(
                root / namespace / name / CONNECTION_PLUGIN
            ),
            loaded_plugin_from_recorded_collection=loader_resolves_plugin(
                root / namespace / name / CONNECTION_PLUGIN
            ),
        )
    message = f"{namespace}.{name} is not installed on the collection path"
    raise CollectionRecordError(message)


def read_collection_version(
    roots: cabc.Sequence[Path], qualified_name: str
) -> str | None:
    """Read one installed collection version from the effective search path.

    Parameters
    ----------
    roots
        Collection roots in the same order the gate gives Ansible.
    qualified_name
        The allowlisted namespace and collection name separated by a dot.

    Returns
    -------
    str | None
        The first installed copy's manifest version, or ``None`` when it is
        absent or unreadable. No pin or later copy substitutes for missing
        evidence from the copy the effective path selects.
    """
    namespace, name = qualified_name.split(".", maxsplit=1)
    try:
        for root in roots:
            manifest = _manifest(root, namespace, name)
            if _is_regular_file(manifest):
                return _manifest_version(manifest, namespace, name)
            # A source checkout without a manifest still shadows later copies,
            # and one that cannot be examined might, so neither lets a later
            # copy stand in for it.
            if _is_directory(manifest.parent):
                return None
    except CollectionRecordError:
        return None
    return None
