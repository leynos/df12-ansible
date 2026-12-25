"""Read what the trust decision judges, changing nothing.

Both readers report a failure as a ``ManifestState`` rather than raising.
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
)


def _read_map(manifest: Path, key: str) -> dict[str, typ.Any] | ManifestState:
    """Read the map a manifest holds under ``key``, empty when it has none.

    Parameters
    ----------
    manifest : Path
        The ``package.json`` to read.
    key : str
        The member to take.

    Returns
    -------
    dict[str, Any] | ManifestState
        The map, or why there is none.
    """
    try:
        if not manifest.exists():
            return ManifestState.NOT_INSTALLED
        data = _bun_common.read_json_document(manifest)
    except (OSError, ValueError):
        return ManifestState.UNCLEAR
    member = data.get(key, {}) if isinstance(data, dict) else None
    return member if isinstance(member, dict) else ManifestState.WRONG_SHAPE


def read_installed_scripts(
    global_dir: str, name: str
) -> InstalledScripts | ManifestState:
    """Read the scripts of the installed package.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Installed package name.

    Returns
    -------
    InstalledScripts | ManifestState
        The script map and whether a ``binding.gyp`` sits beside it, or why
        neither can be told.
    """
    manifest: Path = _bun_common.package_json_path(global_dir, name)
    scripts = _read_map(manifest, "scripts")
    if isinstance(scripts, ManifestState):
        return scripts
    try:
        has_binding_gyp = (manifest.parent / "binding.gyp").exists()
    except OSError:
        return ManifestState.UNCLEAR
    return InstalledScripts(scripts, has_binding_gyp)


def read_recorded_target(global_dir: str, name: str) -> str | ManifestState | None:
    """Read the target Bun's global manifest records for a package.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Installed package name.

    Returns
    -------
    str | ManifestState | None
        The target, ``None`` when there is no entry, or why the manifest cannot
        give one.
    """
    dependencies = _read_map(Path(global_dir) / "package.json", "dependencies")
    if isinstance(dependencies, ManifestState):
        return dependencies
    target = dependencies.get(name)
    if target is None or isinstance(target, str):
        return target
    return ManifestState.WRONG_SHAPE
