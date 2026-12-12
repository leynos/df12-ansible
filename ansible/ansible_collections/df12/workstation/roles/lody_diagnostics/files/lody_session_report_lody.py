"""Read allowlisted Lody responses for the installed ``lody-session-report``.

The module owns the command's only subprocess call and the argument allowlist
that guards it. Every vector names one read-only workspace or session
operation; anything else is rejected before a process starts.
"""

import argparse
import datetime as dt
import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - allowlisted read-only Lody CLI reads; removal tracked by issue #438.

WORKSPACE_LIST = ("workspace", "list")
SESSION_LIST = ("session", "list")
SESSION_SHOW = ("session", "show")
SESSION_HISTORY = ("session", "history")
ALLOWED_OPERATIONS = frozenset({
    WORKSPACE_LIST,
    SESSION_LIST,
    SESSION_SHOW,
    SESSION_HISTORY,
})
# Only the session reads have a local cache the CLI can answer from offline.
OFFLINE_OPERATIONS = frozenset({SESSION_LIST, SESSION_SHOW, SESSION_HISTORY})
# The response flags belong to this module, so a caller cannot smuggle its own.
RESERVED_FLAGS = frozenset({"--json", "--offline", "--sync"})


class LodyCliError(RuntimeError):
    """A Lody response was not allowlisted, or carried no usable JSON."""


def cli(arguments: list[str], options: argparse.Namespace) -> dict[str, object]:
    """Read one allowlisted Lody JSON response through a bounded subprocess.

    Parameters
    ----------
    arguments : list[str]
        The workspace or session operation, without response flags.
    options : argparse.Namespace
        Parsed options carrying the CLI path, timeout and sync preference.

    Returns
    -------
    dict[str, object]
        The decoded response whose ``ok`` field is true.

    Raises
    ------
    LodyCliError
        The vector is not allowlisted, or no usable response was read.
    """
    _require_allowed(arguments)
    argv = [options.lody, *arguments, "--json"]
    if not options.sync and tuple(arguments[:2]) in OFFLINE_OPERATIONS:
        argv.append("--offline")
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv list, never a shell; removal tracked by issue #438.
        argv,
        capture_output=True,
        text=True,
        timeout=options.timeout,
        check=False,
    )
    for line in reversed(result.stdout.splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if _is_ok(data, result.returncode):
            return data
    message = f"Lody lookup failed (exit {result.returncode}); no valid JSON response"
    raise LodyCliError(message)


def _require_allowed(arguments: list[str]) -> None:
    """Reject any vector outside the fixed read-only allowlist.

    Parameters
    ----------
    arguments : list[str]
        Candidate operation arguments.

    Raises
    ------
    LodyCliError
        The operation is unknown, or the caller supplied a reserved flag.
    """
    operation = tuple(arguments[:2])
    if operation not in ALLOWED_OPERATIONS:
        message = f"Refusing unreviewed Lody operation: {' '.join(arguments[:2])}"
        raise LodyCliError(message)
    reserved = sorted(RESERVED_FLAGS.intersection(arguments))
    if reserved:
        message = f"Lody response flags are owned by this command: {reserved}"
        raise LodyCliError(message)


def _is_ok(data: object, returncode: int) -> bool:
    """Report whether a decoded payload is a successful response envelope.

    Parameters
    ----------
    data : object
        One decoded JSON payload.
    returncode : int
        Exit status of the CLI invocation.

    Returns
    -------
    bool
        Whether the payload is a successful response object.
    """
    if not isinstance(data, dict):
        return False
    return data.get("ok") is True and returncode == 0


def timestamp(value: object) -> dt.datetime | None:
    """Normalize API milliseconds and ISO timestamps to UTC.

    Parameters
    ----------
    value : object
        Timestamp field from a Lody response, which may be malformed.

    Returns
    -------
    datetime | None
        An aware UTC timestamp, or ``None`` when the value is unusable.
    """
    try:
        match value:
            case int() | float():
                return dt.datetime.fromtimestamp(value / 1000, dt.UTC)
            case str() if value:
                result = dt.datetime.fromisoformat(value)
                return result.astimezone(dt.UTC) if result.tzinfo else None
    except (ValueError, OverflowError, OSError):
        pass
    return None
