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
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_reads import (
    read_installed_scripts as read_installed_scripts,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_reads import (
    read_recorded_target as read_recorded_target,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    InstalledScripts as InstalledScripts,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    ManifestState as ManifestState,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    has_something_to_run as has_something_to_run,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    may_need_trust as may_need_trust,
)

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


@dataclasses.dataclass(frozen=True, slots=True)
class TrustRequest:
    """One ``bun pm trust`` that a run may need."""

    name: str
    cmd: list[str]
    env: dict[str, str]
    global_dir: str


def may_have_scripts(global_dir: str, name: str) -> bool:
    """Read the two manifests and judge them with ``may_need_trust``.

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
    return may_need_trust(
        read_installed_scripts(global_dir, name),
        read_recorded_target(global_dir, name),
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

    Whether to trust has been decided by then; this reads no files.

    Parameters
    ----------
    module : AnsibleModule
        The running module, used for command execution and failure.
    request : TrustRequest
        The trust that was decided on.

    Returns
    -------
    dict[str, Any]
        The trust command and its output.
    """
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
