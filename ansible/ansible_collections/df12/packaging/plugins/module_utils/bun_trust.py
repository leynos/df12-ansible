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
    describe_faults,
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
    TrustDecision as TrustDecision,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    Unread as Unread,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    decide_trust as decide_trust,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    has_something_to_run as has_something_to_run,
)

if typ.TYPE_CHECKING:

    class CommandRunner(typ.Protocol):
        """Run one command, returning its exit status and output."""

        def __call__(
            self, cmd: list[str], *, env: dict[str, str], cwd: str
        ) -> tuple[int, str, str]:
            """Run ``cmd``."""


@dataclasses.dataclass(frozen=True, slots=True)
class TrustRequest:
    """One ``bun pm trust`` that a run may need."""

    name: str
    cmd: list[str]
    env: dict[str, str]
    global_dir: str


@dataclasses.dataclass(frozen=True, slots=True)
class TrustVerdict:
    """A trust decision, and what to warn of in reaching it."""

    decision: TrustDecision
    warning: str | None = None


def decide(global_dir: str, name: str) -> TrustVerdict:
    """Read the two manifests and judge them with ``decide_trust``.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Installed package name.

    Returns
    -------
    TrustVerdict
        The decision, with a warning for a manifest that was at fault.

    Examples
    --------
    >>> decide("/nonexistent", "tool").decision.value
    'could_not_tell'
    """
    installed = read_installed_scripts(global_dir, name)
    target = read_recorded_target(global_dir, name)
    warning = describe_faults(installed, target)
    return TrustVerdict(decide_trust(installed, target), warning)


def plan(global_dir: str, name: str, *, installs_first: bool) -> TrustVerdict:
    """Decide what a run should plan for a requested trust.

    Before an install there is no manifest for the new version, so an untrusted
    package is left to be decided once it is installed.

    Failure contract: a global manifest that cannot be read or decoded is a
    ``ValueError`` naming the path and cause, because whether the package is
    already trusted cannot then be told. ``decide`` raises nothing.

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
    TrustVerdict
        The decision the plan starts from.
    """
    if _bun_common.is_trusted_dependency(global_dir, name):
        return TrustVerdict(TrustDecision.ALREADY_TRUSTED)
    if installs_first:
        return TrustVerdict(TrustDecision.DECIDED_AFTER_INSTALL)
    return decide(global_dir, name)


class TrustFailedError(Exception):
    """``bun pm trust`` exited with a failure that is not Bun's idempotent one."""

    def __init__(self, result: dict[str, typ.Any]) -> None:
        """Keep the module result that reports the failure."""
        super().__init__(result["msg"])
        self.result = result


def run(request: TrustRequest, runner: CommandRunner) -> dict[str, typ.Any]:
    """Run ``bun pm trust``, tolerating Bun's idempotent failure.

    Whether to trust has been decided by then; this reads no files.

    Parameters
    ----------
    request : TrustRequest
        The trust that was decided on.
    runner : CommandRunner
        Runs a command with an environment and a working directory, returning
        its exit status and output.

    Returns
    -------
    dict[str, Any]
        The trust command and its output.

    Raises
    ------
    TrustFailedError
        If the command fails, carrying what the module is to report.
    """
    rc, stdout, stderr = runner(request.cmd, env=request.env, cwd=request.global_dir)
    if rc != 0 and not _bun_common.trust_result_is_idempotent(stderr):
        raise TrustFailedError({
            "msg": (
                f"Failed to trust Bun post-install scripts for package {request.name}"
            ),
            "rc": rc,
            "stdout": stdout,
            "stderr": stderr,
            "cmd": request.cmd,
        })
    return {"trust_cmd": request.cmd, "trust_stdout": stdout, "trust_stderr": stderr}
