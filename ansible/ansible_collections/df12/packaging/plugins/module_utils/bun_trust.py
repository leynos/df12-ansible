"""Decide whether a Bun package has scripts to trust, and trust them.

Bun records a package in ``trustedDependencies`` only when trusting it ran a
script. Asking it to trust a package that has none succeeds, records nothing and
so would be repeated, and reported as a change, on every run.
"""

from __future__ import annotations

import dataclasses
import enum
import typing as typ
import urllib.parse

from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common as _bun_common,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

    from ansible.module_utils.basic import AnsibleModule

_INSTALL_SCRIPTS = frozenset({"preinstall", "install", "postinstall"})
# Bun runs these too for a package it resolved from a git repository.
_SOURCE_SCRIPTS = frozenset({"preprepare", "prepare", "postprepare"})
# How Bun 1.4.3 infers a resolution from a recorded target (``dependency.rs``).
_GIT_PREFIXES = (
    "git://",
    "git+file:",
    "git+http://",
    "git+https://",
    "git+ssh:",
    "ssh:",
    "bitbucket:",
    "gist:",
    "github:",
    "gitlab:",
    "sourcehut:",
)
# A registry range or version, or a local folder or tarball.
_OTHER_PREFIXES = ("file:", "link:", "workspace:", *"./~=<>^*|0123456789")
_TARBALL_SUFFIXES = (".tar", ".tar.gz", ".tgz")
_GIT_HOSTS = frozenset({
    "bitbucket.org",
    "gist.github.com",
    "git.sr.ht",
    "github.com",
    "gitlab.com",
})


@dataclasses.dataclass(frozen=True, slots=True)
class TrustRequest:
    """One ``bun pm trust`` that a run may need."""

    name: str
    cmd: list[str]
    env: dict[str, str]
    global_dir: str
    installs_first: bool


def _url_may_be_git(url: str) -> bool:
    """Return whether Bun may resolve an ``http`` URL as a git repository.

    Parameters
    ----------
    url : str
        The recorded ``http`` or ``https`` target.

    Returns
    -------
    bool
        ``False`` for a URL that Bun takes as a tarball.
    """
    parts = urllib.parse.urlsplit(url)
    if (parts.hostname or "").removeprefix("www.") not in _GIT_HOSTS:
        return False
    if parts.netloc != "github.com":
        return True
    is_tarball = parts.path.lower().endswith(_TARBALL_SUFFIXES)
    return not (is_tarball or parts.path.split("/")[3:4] == ["tarball"])


def _may_be_git(target: str | None) -> bool:
    """Return ``False`` only when Bun certainly did not resolve a git package.

    Parameters
    ----------
    target : str | None
        The target recorded in the global manifest.

    Returns
    -------
    bool
        ``True`` for a git target and for one that cannot be told.
    """
    if target is None:
        return True
    if target.startswith("npm:"):
        _, _, aliased = target.removeprefix("npm:").removeprefix("@").partition("@")
        return bool(aliased) and _may_be_git(aliased)
    if target.startswith(_GIT_PREFIXES):
        return True
    if target.startswith(("http://", "https://")):
        return _url_may_be_git(target)
    if target.startswith(_OTHER_PREFIXES) or target.lower().endswith(_TARBALL_SUFFIXES):
        return False
    # What remains is ``owner/repo``, ``user@host:path`` or a distribution tag.
    return "/" in target or ":" in target


class ManifestState(enum.Enum):
    """Why an installed manifest gave no scripts to judge."""

    NOT_INSTALLED = enum.auto()
    # Malformed, of the wrong shape, or unreadable.
    UNCLEAR = enum.auto()


@dataclasses.dataclass(frozen=True, slots=True)
class InstalledScripts:
    """What an installed package declares for Bun to run."""

    scripts: cabc.Mapping[str, object]
    has_binding_gyp: bool


def read_installed_scripts(
    global_dir: str, name: str
) -> InstalledScripts | ManifestState:
    """Read the scripts of the installed package, changing nothing.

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
    manifest: pathlib.Path = _bun_common.package_json_path(global_dir, name)
    try:
        if not manifest.exists():
            return ManifestState.NOT_INSTALLED
        data = _bun_common.read_json_document(manifest)
        has_binding_gyp = (manifest.parent / "binding.gyp").exists()
    except (OSError, ValueError):
        return ManifestState.UNCLEAR
    scripts = data.get("scripts", {}) if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return ManifestState.UNCLEAR
    return InstalledScripts(scripts, has_binding_gyp)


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
    if _may_be_git(target):
        wanted |= _SOURCE_SCRIPTS
    return has_binding_gyp or bool(wanted & declared)


def may_have_scripts(global_dir: str, name: str) -> bool:
    """Return whether the installed package may have scripts for Bun to run.

    What cannot be told is taken as "may": when nothing is installed, or the
    installed or global manifest is malformed, of the wrong shape or
    unreadable, the answer is ``True`` and ``bun pm trust`` is left to run, or
    to fail with its own report.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Installed package name.

    Returns
    -------
    bool
        ``False`` when there is certainly nothing to trust.

    Examples
    --------
    >>> may_have_scripts("/nonexistent", "tool")
    True
    """
    installed = read_installed_scripts(global_dir, name)
    if isinstance(installed, ManifestState):
        return True
    try:
        target = _bun_common.read_installed_target(global_dir, name)
    except ValueError:
        return True
    return has_something_to_run(
        target, installed.scripts, has_binding_gyp=installed.has_binding_gyp
    )


def is_needed(global_dir: str, name: str, *, installs_first: bool) -> bool:
    """Return whether a run should plan to trust the package.

    Before an install there is no manifest for the new version, so an untrusted
    package is planned for and decided again once it is installed.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Package name.
    installs_first : bool
        Whether the run installs the package before it could trust it.

    Returns
    -------
    bool
        Whether the package is untrusted and may have scripts.
    """
    if _bun_common.is_trusted_dependency(global_dir, name):
        return False
    return installs_first or may_have_scripts(global_dir, name)


def run(module: AnsibleModule, request: TrustRequest) -> dict[str, typ.Any]:
    """Run ``bun pm trust``, tolerating Bun's idempotent failure.

    Nothing runs when the package just installed turns out to have no script.

    Parameters
    ----------
    module : AnsibleModule
        The running module, used for command execution and failure.
    request : TrustRequest
        The trust the run planned.

    Returns
    -------
    dict[str, Any]
        The trust command and its output, or nothing when none ran.
    """
    if request.installs_first and not may_have_scripts(
        request.global_dir, request.name
    ):
        return {}
    rc, stdout, stderr = _bun_common.run(
        module, request.cmd, env=request.env, cwd=request.global_dir
    )
    if rc != 0 and not _bun_common.trust_result_is_idempotent(stderr):
        module.fail_json(
            msg=f"Failed to trust Bun post-install scripts for package {request.name}",
            rc=rc,
            stdout=stdout,
            stderr=stderr,
            cmd=request.cmd,
        )
    return {"trust_cmd": request.cmd, "trust_stdout": stdout, "trust_stderr": stderr}
