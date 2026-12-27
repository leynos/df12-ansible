"""Judge, from what was read, whether Bun has a script to run for a package.

Nothing here opens a file or runs a process. The values it judges come from
``bun_manifest_reads``.
"""

from __future__ import annotations

import dataclasses
import enum
import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    Unread,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_INSTALL_SCRIPTS = frozenset({"preinstall", "install", "postinstall"})
# Bun runs these too for a package it resolved from a git repository.
_SOURCE_SCRIPTS = frozenset({"preprepare", "prepare", "postprepare"})


class GitOrigin(enum.Enum):
    """Whether an installed package may have come from a git repository.

    Attributes
    ----------
    YES : GitOrigin
        The recorded target may name a git repository.
    NO : GitOrigin
        It names something else.
    UNTOLD : GitOrigin
        There is no target to judge.
    """

    YES = enum.auto()
    NO = enum.auto()
    UNTOLD = enum.auto()


class TrustDecision(enum.Enum):
    """Why trust is or is not asked for, as the module reports it.

    Attributes
    ----------
    ALREADY_TRUSTED : TrustDecision
        The global manifest lists the package as trusted.
    NO_SCRIPTS : TrustDecision
        Bun would have no script to run.
    HAS_SCRIPTS : TrustDecision
        It would have one.
    COULD_NOT_TELL : TrustDecision
        A manifest left it unknown, so trust is asked for.
    DECIDED_AFTER_INSTALL : TrustDecision
        The package is not installed yet; a plan asks for trust and decides
        again once it is.
    """

    ALREADY_TRUSTED = "already_trusted"
    NO_SCRIPTS = "no_scripts"
    HAS_SCRIPTS = "has_scripts"
    COULD_NOT_TELL = "could_not_tell"
    DECIDED_AFTER_INSTALL = "decided_after_install"

    @property
    def asks_for_trust(self) -> bool:
        """Whether a run plans or runs ``bun pm trust``.

        Returns
        -------
        bool
            ``False`` for a trusted package and for one with no script.
        """
        return self not in {
            TrustDecision.ALREADY_TRUSTED,
            TrustDecision.NO_SCRIPTS,
        }


@dataclasses.dataclass(frozen=True, slots=True)
class InstalledScripts:
    """What an installed package declares for Bun to run.

    Attributes
    ----------
    scripts : collections.abc.Mapping[str, object]
        The installed manifest's ``scripts`` map.
    has_binding_gyp : bool
        Whether a ``binding.gyp`` sits beside the manifest.
    """

    scripts: cabc.Mapping[str, object]
    has_binding_gyp: bool


def has_something_to_run(
    origin: GitOrigin,
    scripts: cabc.Mapping[str, object],
    *,
    has_binding_gyp: bool,
) -> bool:
    """Return whether Bun would have a script to run for a package.

    As for Bun, an empty script is none. The ``prepare`` scripts count unless
    the package is known not to have come from git. A package with a
    ``binding.gyp`` has an install script of Bun's own even so.

    Parameters
    ----------
    origin : GitOrigin
        Whether the package may have come from git.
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
    >>> has_something_to_run(GitOrigin.NO, {"prepare": "x"}, has_binding_gyp=False)
    False
    """
    declared = {
        key for key, value in scripts.items() if isinstance(value, str) and value
    }
    wanted = _INSTALL_SCRIPTS
    if origin is not GitOrigin.NO:
        wanted |= _SOURCE_SCRIPTS
    return has_binding_gyp or bool(wanted & declared)


def decide_trust(
    installed: InstalledScripts | Unread,
    origin: GitOrigin | Unread,
) -> TrustDecision:
    """Say whether trust is to be asked for, given what could be read.

    What cannot be told is asked for: an installed manifest that gave no
    scripts, or a global manifest that left the origin unread. ``bun pm trust``
    is then left to run, or to fail with its own report. An origin that is only
    untold is judged on the scripts.

    Parameters
    ----------
    installed : InstalledScripts | Unread
        What the installed package declares, or why that cannot be told.
    origin : GitOrigin | Unread
        Whether the package may have come from git, or why the global manifest
        could not be made out.

    Returns
    -------
    TrustDecision
        ``COULD_NOT_TELL``, ``HAS_SCRIPTS`` or ``NO_SCRIPTS``.

    Examples
    --------
    >>> idle = InstalledScripts({}, has_binding_gyp=False)
    >>> decide_trust(idle, GitOrigin.NO).value
    'no_scripts'
    """
    if isinstance(installed, Unread) or isinstance(origin, Unread):
        return TrustDecision.COULD_NOT_TELL
    if has_something_to_run(
        origin,
        installed.scripts,
        has_binding_gyp=installed.has_binding_gyp,
    ):
        return TrustDecision.HAS_SCRIPTS
    return TrustDecision.NO_SCRIPTS
