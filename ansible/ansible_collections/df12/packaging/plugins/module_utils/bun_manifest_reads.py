"""Read what the trust decision judges, changing nothing.

Both readers report a failure as an ``Unread`` value, naming the path at fault,
rather than raising.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common as _bun_common,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    InstalledScripts,
    ManifestState,
    Unread,
)

_NOT_LOOKED_UP = "could not be looked up"
_NOT_READ = "could not be read or is not valid JSON"
_WRONG_SHAPE = "does not have the expected shape"


def _look_up(path: Path) -> bool | Unread:
    """Say whether ``path`` is there, on every Python version alike.

    ``Path.exists`` answers ``False`` for any ``OSError`` from Python 3.14, so
    it would take a refused lookup for absence.

    Parameters
    ----------
    path : Path
        The file to look for.

    Returns
    -------
    bool | Unread
        Whether it is there, or that this cannot be told.
    """
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return Unread(ManifestState.UNCLEAR, path, _NOT_LOOKED_UP)
    return True


def _read_map(manifest: Path, key: str) -> dict[str, typ.Any] | Unread:
    """Read the map a manifest holds under ``key``, empty when it has none.

    Parameters
    ----------
    manifest : Path
        The ``package.json`` to read.
    key : str
        The member to take.

    Returns
    -------
    dict[str, Any] | Unread
        The map, or why there is none.
    """
    found = _look_up(manifest)
    if isinstance(found, Unread):
        return found
    if not found:
        return Unread(ManifestState.NOT_INSTALLED, manifest)
    try:
        data = _bun_common.read_json_document(manifest)
    except ValueError:
        return Unread(ManifestState.UNCLEAR, manifest, _NOT_READ)
    member = data.get(key, {}) if isinstance(data, dict) else None
    if isinstance(member, dict):
        return member
    return Unread(ManifestState.WRONG_SHAPE, manifest, _WRONG_SHAPE)


def read_installed_scripts(global_dir: str, name: str) -> InstalledScripts | Unread:
    """Read the scripts of the installed package.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Installed package name.

    Returns
    -------
    InstalledScripts | Unread
        The script map and whether a ``binding.gyp`` sits beside it, or why
        neither can be told.
    """
    manifest: Path = _bun_common.package_json_path(global_dir, name)
    scripts = _read_map(manifest, "scripts")
    if isinstance(scripts, Unread):
        return scripts
    has_binding_gyp = _look_up(manifest.parent / "binding.gyp")
    if isinstance(has_binding_gyp, Unread):
        return has_binding_gyp
    return InstalledScripts(scripts, has_binding_gyp)


def read_recorded_target(global_dir: str, name: str) -> str | Unread | None:
    """Read the target Bun's global manifest records for a package.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Installed package name.

    Returns
    -------
    str | Unread | None
        The target, ``None`` when there is no entry, or why the manifest cannot
        give one.
    """
    manifest = Path(global_dir) / "package.json"
    dependencies = _read_map(manifest, "dependencies")
    if isinstance(dependencies, Unread):
        return dependencies
    target = dependencies.get(name)
    if target is None or isinstance(target, str):
        return target
    return Unread(ManifestState.WRONG_SHAPE, manifest, _WRONG_SHAPE)
