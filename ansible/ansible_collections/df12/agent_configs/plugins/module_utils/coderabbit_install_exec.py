"""Bounded command execution for the CodeRabbit CLI installer.

This is the installer's only process boundary: every external command goes
through ``run_command``, which captures text output and converts a timeout or
launch failure into a typed result instead of an exception.

Public API
----------
CommandResult
    Typed result returned by ``run_command``.
run_command(cmd: tuple[str, ...], cwd: Path | None, timeout: float) -> CommandResult
    Execute a command without a shell and capture its result.

Examples
--------
>>> CommandResult(returncode=0, stdout="ok", stderr="", command=("true",)).returncode
0
"""

from __future__ import annotations

import dataclasses
import subprocess  # ruff: ignore[suspicious-subprocess-import] - this module is the isolated process boundary.
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

COMMAND_TIMEOUT_SECONDS = 30.0


@dataclasses.dataclass(frozen=True, slots=True)
class CommandResult:
    """Typed result for external command execution.

    Parameters
    ----------
    returncode
        Process return code. Timeouts use ``124`` and local launch failures use
        ``1``; read ``timed_out`` and ``started`` to distinguish those
        synthetic values from a real exit status.
    stdout
        Captured standard output text, or an empty string when unavailable.
    stderr
        Captured standard error text or normalized failure message.
    command
        Argument vector that was executed.
    started
        Whether the process actually started.
    timed_out
        Whether the command was killed after exceeding its timeout.

    Returns
    -------
    CommandResult
        Immutable command execution result.

    Examples
    --------
    >>> CommandResult(0, "version", "", ("coderabbit", "-V")).stdout
    'version'
    """

    returncode: int
    stdout: str
    stderr: str
    command: tuple[str, ...]
    started: bool = True
    timed_out: bool = False


def run_command(
    cmd: tuple[str, ...],
    cwd: Path | None = None,
    timeout: float = COMMAND_TIMEOUT_SECONDS,
) -> CommandResult:
    """Run a command without a shell and return a typed result.

    Parameters
    ----------
    cmd
        Argument vector to execute. The command is passed directly to
        ``subprocess.run`` without a shell.
    cwd
        Optional working directory for the command.
    timeout
        Maximum runtime in seconds before returning a timeout-shaped result.

    Returns
    -------
    CommandResult
        Captured command result. Timeout and launch failures are represented as
        non-zero results instead of exceptions.

    """
    try:
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - callers pass catalogued argv lists.
            cmd,
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        stderr = f"command timed out after {timeout:g}s"
        stdout = exc.stdout if isinstance(exc.stdout, str) else ""
        return CommandResult(
            returncode=124,
            stdout=stdout,
            stderr=stderr,
            command=cmd,
            timed_out=True,
        )
    except OSError as exc:
        return CommandResult(
            returncode=1, stdout="", stderr=str(exc), command=cmd, started=False
        )
    return CommandResult(
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
        command=cmd,
    )
