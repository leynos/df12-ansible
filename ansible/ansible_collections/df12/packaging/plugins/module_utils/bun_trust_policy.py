"""Judge, from what was read, whether Bun has a script to run for a package.

Nothing here opens a file or runs a process. The values it judges come from
``bun_manifest_reads``.
"""

from __future__ import annotations

import dataclasses
import enum
import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_resolution as _bun_resolution,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_INSTALL_SCRIPTS = frozenset({"preinstall", "install", "postinstall"})
# Bun runs these too for a package it resolved from a git repository.
_SOURCE_SCRIPTS = frozenset({"preprepare", "prepare", "postprepare"})


class ManifestState(enum.Enum):
    """Why a manifest gave nothing to judge."""

    NOT_INSTALLED = enum.auto()
    # Malformed or unreadable.
    UNCLEAR = enum.auto()
    WRONG_SHAPE = enum.auto()


@dataclasses.dataclass(frozen=True, slots=True)
class InstalledScripts:
    """What an installed package declares for Bun to run."""

    scripts: cabc.Mapping[str, object]
    has_binding_gyp: bool


def has_something_to_run(
    target: str | None,
    scripts: cabc.Mapping[str, object],
    *,
    has_binding_gyp: bool,
) -> bool:
    """Return whether Bun would have a script to run for a package.

    As for Bun, an empty script is none. The ``prepare`` scripts count unless
    ``target`` shows that the package did not come from git. A package with a
    ``binding.gyp`` has an install script of Bun's own even so.

    Parameters
    ----------
    target : str | None
        The target recorded in the global manifest, if any.
    scripts : collections.abc.Mapping[str, object]
        The installed manifest's ``scripts`` map.
    has_binding_gyp : bool
        Whether a ``binding.gyp`` sits beside the manifest.

    Returns
    -------
    bool
        ``False`` when there is nothing to trust.

    Examples
    --------
    >>> has_something_to_run("^1.0.0", {"prepare": "x"}, has_binding_gyp=False)
    False
    """
    declared = {
        key for key, value in scripts.items() if isinstance(value, str) and value
    }
    wanted = _INSTALL_SCRIPTS
    if _bun_resolution.may_be_git(target):
        wanted |= _SOURCE_SCRIPTS
    return has_binding_gyp or bool(wanted & declared)


def may_need_trust(
    installed: InstalledScripts | ManifestState,
    target: str | ManifestState | None,
) -> bool:
    """Return whether trust is to be asked for, given what could be read.

    What cannot be told is taken as "may": an installed manifest that gave no
    scripts, or a global manifest that is malformed or unreadable. ``bun pm
    trust`` is then left to run, or to fail with its own report. A global
    manifest that is absent or of the wrong shape records no target, and the
    scripts are judged without one.

    Parameters
    ----------
    installed : InstalledScripts | ManifestState
        What the installed package declares, or why that cannot be told.
    target : str | ManifestState | None
        The recorded target, ``None`` when there is no entry, or the state of
        the global manifest.

    Returns
    -------
    bool
        ``False`` when there is certainly nothing to trust.

    Examples
    --------
    >>> may_need_trust(ManifestState.UNCLEAR, "^1.0.0")
    True
    """
    if isinstance(installed, ManifestState) or target is ManifestState.UNCLEAR:
        return True
    return has_something_to_run(
        None if isinstance(target, ManifestState) else target,
        installed.scripts,
        has_binding_gyp=installed.has_binding_gyp,
    )
