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
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    ManifestState,
    Unread,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    InstalledScripts,
)

_WRONG_SHAPE = "does not have the expected shape"


def _member_map(
    data: dict[str, typ.Any] | Unread, key: str, manifest: Path
) -> dict[str, typ.Any] | Unread:
    """Take the map a manifest holds under ``key``, empty when it has none.

    Parameters
    ----------
    data : dict[str, Any] | Unread
        What the reader returned.
    key : str
        The member to take.
    manifest : Path
        The file it came from.

    Returns
    -------
    dict[str, Any] | Unread
        The map, or why there is none.
    """
    if isinstance(data, Unread):
        return data
    member = data.get(key, {})
    if isinstance(member, dict):
        return member
    return Unread(ManifestState.WRONG_SHAPE, manifest, _WRONG_SHAPE)


def describe_faults(*reads: object) -> str | None:
    """Name each path that could not be made out, never its contents.

    Parameters
    ----------
    *reads : object
        What each reader returned.

    Returns
    -------
    str | None
        One warning for them all, or ``None`` when none was at fault.
    """
    faults = [
        f"{found.path} {found.problem}"
        for found in reads
        if isinstance(found, Unread) and found.problem
    ]
    if not faults:
        return None
    return f"Bun manifest not understood: {'; '.join(faults)}"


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
    scripts = _member_map(_bun_common.read_manifest(manifest), "scripts", manifest)
    if isinstance(scripts, Unread):
        return scripts
    has_binding_gyp = _bun_common.look_up(manifest.parent / "binding.gyp")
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
    data = _bun_common.read_global_manifest(global_dir)
    dependencies = _member_map(data, "dependencies", manifest)
    if isinstance(dependencies, Unread):
        return dependencies
    target = dependencies.get(name)
    if target is None or isinstance(target, str):
        return target
    return Unread(ManifestState.WRONG_SHAPE, manifest, _WRONG_SHAPE)
