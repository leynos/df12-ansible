"""Read Lody metadata and local transcripts for ``lody-session-tree``.

The module owns the command's only subprocess call and the transcript lookup
that dates a session's last visible activity. Metadata is read offline, so the
command never mutates Lody state.
"""

import argparse
import json
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed offline Lody metadata read; removal tracked by issue #438.
import typing as typ

import lody_session_tree_transcript as transcript_api

LOOKUP_TIMEOUT_SECONDS = 60


class LodyLookupError(RuntimeError):
    """A bounded Lody metadata read did not produce usable session metadata."""


def json_payloads(text: str) -> list[object]:
    """Parse whole-output JSON first, then each line.

    Parameters
    ----------
    text : str
        Complete command output, which may carry transport notices.

    Returns
    -------
    list[object]
        The whole document when it parses, otherwise every parsable line.
    """
    try:
        return [json.loads(text)]
    except (json.JSONDecodeError, RecursionError):
        pass
    payloads = []
    for line in reversed(text.splitlines()):
        try:
            payloads.append(json.loads(line))
        except (json.JSONDecodeError, RecursionError):
            continue
    return payloads


def session_metadata(args: argparse.Namespace) -> dict[str, object]:
    """Read one session's offline metadata from the Lody CLI.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed options carrying ``session_id`` and an optional ``workspace``.

    Returns
    -------
    dict[str, object]
        The session record whose identifier matches the request.
    """
    result = _run_metadata(_metadata_command(args))
    _require_success(result)
    return _session_record(result.stdout, args.session_id)


def _metadata_command(args: argparse.Namespace) -> list[str]:
    """Build the fixed offline metadata read for one session.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed options carrying the session identity.

    Returns
    -------
    list[str]
        The complete CLI argument vector.

    Raises
    ------
    LodyLookupError
        The Lody CLI is not on ``PATH``.
    """
    executable = shutil.which("lody")
    if not executable:
        message = "lody is not on PATH"
        raise LodyLookupError(message)
    command = [executable, "session", "show", args.session_id, "--offline", "--json"]
    if args.workspace:
        command += ["--workspace", args.workspace]
    return command


def _run_metadata(command: list[str]) -> subprocess.CompletedProcess[str]:
    """Run the bounded metadata read.

    Parameters
    ----------
    command : list[str]
        Complete CLI argument vector.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The completed invocation.

    Raises
    ------
    LodyLookupError
        The CLI exceeded its timeout.
    """
    try:
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv from an interpreter list, never a shell; removal tracked by issue #438.
            command,
            capture_output=True,
            text=True,
            timeout=LOOKUP_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        message = (
            f"Lody metadata lookup timed out after {LOOKUP_TIMEOUT_SECONDS} seconds"
        )
        raise LodyLookupError(message) from error


def _require_success(result: subprocess.CompletedProcess[str]) -> None:
    """Reject a metadata read that exited unsuccessfully.

    Parameters
    ----------
    result : subprocess.CompletedProcess[str]
        The completed invocation.

    Raises
    ------
    LodyLookupError
        The CLI reported a non-zero exit status.
    """
    if result.returncode == 0:
        return
    message = f"Lody metadata lookup failed (exit {result.returncode})"
    raise LodyLookupError(message)


def _session_record(output: str, session_id: str) -> dict[str, object]:
    """Select the requested session from the CLI's JSON responses.

    Parameters
    ----------
    output : str
        Complete command output, which may carry transport notices.
    session_id : str
        Normalised session UUID to match.

    Returns
    -------
    dict[str, object]
        The session record whose identifier matches.

    Raises
    ------
    LodyLookupError
        No response carried a matching session record.
    """
    for data in json_payloads(output):
        if _is_session(data, session_id):
            session = typ.cast("dict[str, object]", data)["session"]
            return typ.cast("dict[str, object]", session)
    message = "Lody did not return session metadata; check the ID and --workspace"
    raise LodyLookupError(message)


def _is_session(data: object, session_id: str) -> bool:
    """Report whether a decoded payload is the requested session's envelope.

    Parameters
    ----------
    data : object
        One decoded JSON payload.
    session_id : str
        Normalised session UUID to match.

    Returns
    -------
    bool
        Whether the payload carries a session record with a matching id.
    """
    if not isinstance(data, dict):
        return False
    session = data.get("session")
    return isinstance(session, dict) and session.get("id") == session_id


def last_session_update(meta: dict[str, object]) -> str:
    """Describe when the session last produced visible local activity.

    Parameters
    ----------
    meta : dict[str, object]
        Offline session metadata, including the native transcript identifier.

    Returns
    -------
    str
        An absolute timestamp with its age and evidence source, or ``unknown``.
    """
    return transcript_api.last_session_update(meta)
