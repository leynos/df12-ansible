"""Prevent repository pytest from running a verifier against host services."""

import os
import re
from pathlib import Path


def _command_values(
    event: str, arguments: tuple[object, ...]
) -> tuple[object, ...] | None:
    """Extract command values from supported process-creation events.

    Returns
    -------
    tuple[object, ...] | None
        Command and executable values for a supported event, or ``None`` when
        the event is not handled.
    """
    match event:
        case "subprocess.Popen" | "os.exec" | "os.posix_spawn":
            executable, command = arguments[:2]
        case "os.spawn":
            executable, command = arguments[1:3]
        case "os.system":
            executable, command = None, arguments[0]
        case _:
            return None
    values = command if isinstance(command, list | tuple) else (command,)
    return (*values, executable)


def reject_host_verifier(event: str, arguments: tuple[object, ...]) -> None:
    """Reject subprocess launches containing a real systemd verifier command.

    Parameters
    ----------
    event
        Python audit event name.
    arguments
        Audit event arguments, including the executable and command arguments.

    Raises
    ------
    RuntimeError
        A verifier launch is attempted from ordinary repository pytest.
    """
    values = _command_values(event, arguments)
    if values is None:
        return
    words = re.split(
        r"[\s\"';&|()`<>$]+",
        " ".join(
            os.fsdecode(value)
            for value in values
            if isinstance(value, str | bytes | os.PathLike)
        ),
    )
    if any(Path(word).name == "systemd-analyze" for word in words) and (
        {"verify", "--verify"}.intersection(words)
    ):
        message = (
            "Host systemd verification is prohibited in ordinary pytest; "
            "use the isolated CodeGraph Molecule scenario (systemd #36540)."
        )
        raise RuntimeError(message)
