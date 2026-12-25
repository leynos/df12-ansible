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
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_resolution as _bun_resolution,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    ManifestState,
    Unread,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    GitOrigin,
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
    return recorded_target(
        _bun_common.read_global_manifest(global_dir), global_dir, name
    )


def recorded_target(
    data: dict[str, typ.Any] | Unread, global_dir: str, name: str
) -> str | Unread | None:
    """Take the recorded target from a global manifest already read.

    Parameters
    ----------
    data : dict[str, Any] | Unread
        What ``bun_common.read_global_manifest`` returned.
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
    dependencies = _member_map(data, "dependencies", manifest)
    if isinstance(dependencies, Unread):
        return dependencies
    target = dependencies.get(name)
    if target is None or isinstance(target, str):
        return target
    return Unread(ManifestState.WRONG_SHAPE, manifest, _WRONG_SHAPE)


def git_origin(target: str | Unread | None) -> GitOrigin | Unread:
    """Turn a recorded target into what the trust policy judges.

    Parameters
    ----------
    target : str | Unread | None
        What ``read_recorded_target`` returned.

    Returns
    -------
    GitOrigin | Unread
        Whether the package may have come from git. A malformed or unreadable
        manifest is returned as it came; one with no target to give leaves the
        origin untold.

    Examples
    --------
    >>> git_origin("^1.0.0").name
    'NO'
    """
    if isinstance(target, Unread):
        unclear = target.state is ManifestState.UNCLEAR
        return target if unclear else GitOrigin.UNTOLD
    if target is None:
        return GitOrigin.UNTOLD
    return GitOrigin.YES if _bun_resolution.may_be_git(target) else GitOrigin.NO
