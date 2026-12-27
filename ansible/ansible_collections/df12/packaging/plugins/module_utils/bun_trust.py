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
    git_origin,
    read_installed_scripts,
    recorded_target,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_manifest_state import (
    Unread,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_trust_policy import (
    TrustDecision,
    decide_trust,
)

if typ.TYPE_CHECKING:

    class CommandRunner(typ.Protocol):
        """Run one command, returning its exit status and output."""

        def __call__(
            self, cmd: list[str], *, env: dict[str, str], cwd: str
        ) -> tuple[int, str, str]:
            """Run ``cmd``.

            Parameters
            ----------
            cmd : list[str]
                The argument vector.
            env : dict[str, str]
                Environment variables for the command.
            cwd : str
                Directory to run it in.

            Returns
            -------
            tuple[int, str, str]
                Exit status, standard output and standard error.
            """


@dataclasses.dataclass(frozen=True, slots=True)
class TrustRequest:
    """One ``bun pm trust`` that a run may need.

    Attributes
    ----------
    name : str
        Package to trust.
    cmd : list[str]
        The ``bun pm trust`` argument vector.
    env : dict[str, str]
        Environment the command runs with.
    global_dir : str
        Directory the command runs in.
    """

    name: str
    cmd: list[str]
    env: dict[str, str]
    global_dir: str


@dataclasses.dataclass(frozen=True, slots=True)
class TrustVerdict:
    """A trust decision, and the manifests at fault in reaching it.

    Attributes
    ----------
    decision : TrustDecision
        Whether to ask for trust, and why.
    faults : tuple[Unread, ...]
        The manifests to warn of.
    """

    decision: TrustDecision
    faults: tuple[Unread, ...] = ()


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
        The decision, with each manifest that was at fault.

    Examples
    --------
    >>> decide("/nonexistent", "tool").decision.value
    'could_not_tell'
    """
    manifest = _bun_common.read_global_manifest(global_dir)
    return _judge(global_dir, name, manifest)


def _judge(
    global_dir: str, name: str, manifest: dict[str, typ.Any] | Unread
) -> TrustVerdict:
    """Judge a package with the global manifest already read.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Installed package name.
    manifest : dict[str, Any] | Unread
        What ``bun_common.read_global_manifest`` returned.

    Returns
    -------
    TrustVerdict
        The decision, with each manifest that was at fault.
    """
    installed = read_installed_scripts(global_dir, name)
    target = recorded_target(manifest, global_dir, name)
    faults = tuple(
        found
        for found in (installed, target)
        if isinstance(found, Unread) and found.problem
    )
    return TrustVerdict(decide_trust(installed, git_origin(target)), faults)


def plan(
    global_dir: str,
    name: str,
    manifest: dict[str, typ.Any] | Unread,
    *,
    installs_first: bool,
) -> TrustVerdict:
    """Decide what a run should plan for a requested trust.

    Before an install there is no manifest for the new version, so an untrusted
    package is left to be decided once it is installed.

    Parameters
    ----------
    global_dir : str
        Bun global installation directory.
    name : str
        Package name.
    manifest : dict[str, Any] | Unread
        The global manifest, as ``bun_common.require_global_manifest`` gave it.
    installs_first : bool
        Whether the run installs the package before it could trust it.

    Returns
    -------
    TrustVerdict
        The decision the plan starts from.
    """
    if not isinstance(manifest, Unread) and _bun_common.lists_as_trusted(
        manifest, name
    ):
        return TrustVerdict(TrustDecision.ALREADY_TRUSTED)
    if installs_first:
        return TrustVerdict(TrustDecision.DECIDED_AFTER_INSTALL)
    return _judge(global_dir, name, manifest)


@dataclasses.dataclass(slots=True, eq=False)
class TrustFailedError(Exception):
    """``bun pm trust`` exited with a failure that is not Bun's idempotent one.

    Attributes
    ----------
    name : str
        Package being trusted.
    rc : int
        Exit status of the command.
    stdout : str
        Its standard output.
    stderr : str
        Its standard error.
    cmd : list[str]
        The command that ran.
    """

    name: str
    rc: int
    stdout: str
    stderr: str
    cmd: list[str]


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
        If the command fails, carrying what it returned.
    """
    rc, stdout, stderr = runner(request.cmd, env=request.env, cwd=request.global_dir)
    if rc != 0 and not _bun_common.trust_result_is_idempotent(stderr):
        raise TrustFailedError(request.name, rc, stdout, stderr, request.cmd)
    return {"trust_cmd": request.cmd, "trust_stdout": stdout, "trust_stderr": stderr}
