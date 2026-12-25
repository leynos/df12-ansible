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
    import pathlib

_INSTALL_SCRIPTS = frozenset({"preinstall", "install", "postinstall"})
# Bun runs these too for a package it resolved from a git repository.
_SOURCE_SCRIPTS = frozenset({"preprepare", "prepare", "postprepare"})


class ManifestState(enum.Enum):
    """Why a manifest gave nothing to judge."""

    NOT_INSTALLED = enum.auto()
    # Malformed or unreadable.
    UNCLEAR = enum.auto()
    WRONG_SHAPE = enum.auto()


class TrustDecision(enum.Enum):
    """Why trust is or is not asked for, as the module reports it."""

    ALREADY_TRUSTED = "already_trusted"
    NO_SCRIPTS = "no_scripts"
    HAS_SCRIPTS = "has_scripts"
    COULD_NOT_TELL = "could_not_tell"
    DECIDED_AFTER_INSTALL = "decided_after_install"

    @property
    def asks_for_trust(self) -> bool:
        """Whether a run plans or runs ``bun pm trust``."""
        return self not in {
            TrustDecision.ALREADY_TRUSTED,
            TrustDecision.NO_SCRIPTS,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class Unread:
    """A manifest that gave nothing to judge, and the path at fault."""

    state: ManifestState
    path: pathlib.Path
    # What to warn of; nothing for a manifest that is simply absent.
    problem: str | None = None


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


def decide_trust(
    installed: InstalledScripts | Unread,
    target: str | Unread | None,
) -> TrustDecision:
    """Say whether trust is to be asked for, given what could be read.

    What cannot be told is asked for: an installed manifest that gave no
    scripts, or a global manifest that is malformed or unreadable. ``bun pm
    trust`` is then left to run, or to fail with its own report. A global
    manifest that is absent or of the wrong shape records no target, and the
    scripts are judged without one.

    Parameters
    ----------
    installed : InstalledScripts | Unread
        What the installed package declares, or why that cannot be told.
    target : str | Unread | None
        The recorded target, ``None`` when there is no entry, or why the global
        manifest gave none.

    Returns
    -------
    TrustDecision
        ``COULD_NOT_TELL``, ``HAS_SCRIPTS`` or ``NO_SCRIPTS``.

    Examples
    --------
    >>> from pathlib import Path
    >>> unread = Unread(ManifestState.UNCLEAR, Path("package.json"))
    >>> decide_trust(unread, "^1.0.0").value
    'could_not_tell'
    """
    recorded = None if isinstance(target, Unread) else target
    unclear_target = isinstance(target, Unread) and target.state is (
        ManifestState.UNCLEAR
    )
    if isinstance(installed, Unread) or unclear_target:
        return TrustDecision.COULD_NOT_TELL
    if has_something_to_run(
        recorded,
        installed.scripts,
        has_binding_gyp=installed.has_binding_gyp,
    ):
        return TrustDecision.HAS_SCRIPTS
    return TrustDecision.NO_SCRIPTS
