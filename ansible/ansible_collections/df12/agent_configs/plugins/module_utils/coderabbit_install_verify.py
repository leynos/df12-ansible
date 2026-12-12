"""Typed verification outcome for the CodeRabbit CLI installer.

Verification runs ``coderabbit -V`` through the command adapter and reports a
bounded failure that distinguishes a real exit status from a timeout, launch
failure, or signal. It performs no logging or console output: the installer
orchestration boundary records the outcome, so this module stays a pure command
and staging flow.

Public API
----------
VerificationError
    Error raised when verification fails, carrying the command's real return
    code (or ``None``) and bounded diagnostic output.
verify_installation(
    bin_dir: Path, *, binary_path=None, runner=None, stage=None
) -> str | None
    Run ``coderabbit -V`` and return a staging cleanup note, if any.
"""

from __future__ import annotations

import collections.abc as cabc
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_exec import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    CommandResult,
    run_command,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_platform import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    InstallerError,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_staging import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    cleanup_staging,
    stage_verified_binary,
)

DIAGNOSTIC_LIMIT = 500

type Runner = cabc.Callable[[tuple[str, ...]], CommandResult]
type Stager = cabc.Callable[[Path, Path], Path]


class VerificationError(InstallerError):
    """Raised when the published binary fails its verification command.

    Parameters
    ----------
    returncode
        Exit status reported by ``coderabbit -V``, or ``None`` when the
        command timed out, could not start, or ended by signal and so reported
        no ordinary status.
    diagnostic
        Bounded standard error or standard output from the command, so the
        operator sees why verification failed without an unbounded dump.

    Examples
    --------
    >>> error = VerificationError(1, "exec format error")
    >>> error.returncode, error.diagnostic
    (1, 'exec format error')
    """

    def __init__(self, returncode: int | None, diagnostic: str) -> None:
        """Record the verification command's status and bounded output."""
        super().__init__("could not verify CodeRabbit CLI install")
        self.returncode = returncode
        self.diagnostic = diagnostic


def _bounded_diagnostic(result: CommandResult) -> str:
    """Return bounded, single-line command output for a diagnostic."""  # ruff: ignore[docstring-missing-returns] - private helper contract.
    detail = " ".join((result.stderr.strip() or result.stdout.strip()).split())
    if len(detail) <= DIAGNOSTIC_LIMIT:
        return detail
    return f"{detail[:DIAGNOSTIC_LIMIT]}..."


def _verification_diagnostic(result: CommandResult) -> str:
    """Return a bounded diagnostic that names how the command failed."""  # ruff: ignore[docstring-missing-returns] - private helper contract.
    diagnostic = _bounded_diagnostic(result)
    if result.timed_out:
        return f"command timed out: {diagnostic}"
    if not result.started:
        return f"command did not start: {diagnostic}"
    if result.returncode < 0:
        return f"command ended by signal {-result.returncode}: {diagnostic}"
    return diagnostic


def _raise_failure(result: CommandResult, cleanup_note: str | None) -> None:
    """Raise the verification failure, preserving a cleanup note."""  # ruff: ignore[docstring-missing-exception] - contract of the public caller.
    diagnostic = _verification_diagnostic(result)
    if cleanup_note:
        diagnostic = f"{diagnostic}; {cleanup_note}"
    reported = result.started and not result.timed_out and result.returncode >= 0
    raise VerificationError(result.returncode if reported else None, diagnostic)


def verify_installation(
    bin_dir: Path,
    *,
    binary_path: Path | None = None,
    runner: Runner | None = None,
    stage: Stager | None = None,
) -> str | None:
    """Run ``coderabbit -V`` on a binary before or after publication.

    Parameters
    ----------
    bin_dir
        Install directory that contains the published binary.
    binary_path
        Extracted binary to verify before publication. When supplied, an
        executable copy is staged in *bin_dir* and removed afterwards, so
        archive mode bits and a ``noexec`` temporary filesystem cannot cause a
        false verification failure.
    runner
        Command runner seam. ``None`` uses ``run_command``.
    stage
        Staging seam used when *binary_path* is supplied. ``None`` uses
        ``stage_verified_binary``.

    Returns
    -------
    str or None
        A warning when the staging copy could not be removed, otherwise
        ``None``. The installer orchestration boundary reports it.

    Raises
    ------
    VerificationError
        Raised, carrying the command's real exit status (or ``None`` when it
        never started, timed out, or ended by signal) and bounded output, when
        the binary cannot be verified with ``coderabbit -V``.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by _raise_failure.
    verify = runner or run_command
    if binary_path is None:
        result = verify((str(bin_dir / "coderabbit"), "-V"))
        if result.returncode != 0:
            _raise_failure(result, None)
        return None
    stage_binary = stage or stage_verified_binary
    staging_path = stage_binary(binary_path, bin_dir)
    try:
        result = verify((str(staging_path), "-V"))
    finally:
        cleanup_note = cleanup_staging(staging_path)
    if result.returncode != 0:
        _raise_failure(result, cleanup_note)
    return cleanup_note
