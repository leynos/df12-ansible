"""Decide whether a Bun package has scripts to trust, and trust them.

Bun records a package in ``trustedDependencies`` only when trusting it ran a
script. Asking it to trust a package that has none succeeds, records nothing and
so would be repeated, and reported as a change, on every run.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common as _bun_common,
)

if typ.TYPE_CHECKING:
    import pathlib

    from ansible.module_utils.basic import AnsibleModule

_INSTALL_SCRIPTS = frozenset({"preinstall", "install", "postinstall"})
# Bun runs these too for a package it builds from source, such as a git one.
_SOURCE_SCRIPTS = frozenset({"preprepare", "prepare", "postprepare"})


@dataclasses.dataclass(frozen=True, slots=True)
class TrustRequest:
    """One ``bun pm trust`` that a run may need."""

    name: str
    cmd: list[str]
    env: dict[str, str]
    global_dir: str
    from_spec: bool
    installs_first: bool


def may_have_scripts(global_dir: str, name: str, *, from_spec: bool) -> bool:
    """Return whether the installed package may have scripts for Bun to run.

    Only a readable manifest that declares none rules them out. A package with a
    ``binding.gyp`` has an install script of Bun's own even so.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Installed package name.
    from_spec : bool
        Whether the package came from an explicit specifier, whose ``prepare``
        scripts Bun runs as well.

    Returns
    -------
    bool
        ``False`` when there is certainly nothing to trust.

    Examples
    --------
    >>> may_have_scripts("/nonexistent", "tool", from_spec=False)
    True
    """
    manifest: pathlib.Path = _bun_common.package_json_path(global_dir, name)
    try:
        data = _bun_common.read_json_document(manifest)
    except ValueError:
        return True
    if not isinstance(data, dict):
        return True
    scripts = data.get("scripts", {})
    if not isinstance(scripts, dict):
        return True
    wanted = _INSTALL_SCRIPTS | _SOURCE_SCRIPTS if from_spec else _INSTALL_SCRIPTS
    return bool(wanted & scripts.keys()) or (manifest.parent / "binding.gyp").exists()


def is_needed(request: TrustRequest) -> bool:
    """Return whether a run should plan to trust the package.

    Before an install there is no manifest for the new version, so an untrusted
    package is planned for and decided again once it is installed.

    Parameters
    ----------
    request : TrustRequest
        The trust the run may need.

    Returns
    -------
    bool
        Whether the package is untrusted and may have scripts.
    """
    if _bun_common.is_trusted_dependency(request.global_dir, request.name):
        return False
    return request.installs_first or may_have_scripts(
        request.global_dir, request.name, from_spec=request.from_spec
    )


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
        request.global_dir, request.name, from_spec=request.from_spec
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
