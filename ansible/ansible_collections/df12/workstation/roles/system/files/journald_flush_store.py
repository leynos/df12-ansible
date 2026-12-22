"""The script's own memory: stamps of when it last failed or noted a wait.

A stamp is a file in the state directory holding the time it was written. They
carry state between runs of a oneshot service: a ``failed`` stamp starts the
back-off, and a ``waiting`` stamp keeps the wait to one log line. The directory
comes from ``Environment.paths``, so the tests point it at a temporary tree.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

    from journald_flush_host import Environment, Files


class StampError(ValueError):
    """A stamp file exists but does not hold a time."""


def read_stamp(files: Files, path: Path) -> float | None:
    """Read the time a stamp file recorded.

    Parameters
    ----------
    files : Files
        The adapter to read through.
    path : Path
        The stamp file.

    Returns
    -------
    float | None
        The recorded time, or None when there is no such stamp.

    Raises
    ------
    StampError
        If the file exists but does not hold a time. Treating it as absent
        would silently switch the back-off off.
    """
    try:
        text = files.read_text(path)
    except FileNotFoundError:
        return None
    try:
        return float(text.strip())
    except ValueError as error:
        message = f"the stamp {path} does not hold a time: {text.strip()[:40]!r}"
        raise StampError(message) from error


def write_stamp(environment: Environment, name: str) -> None:
    """Record the current time in the stamp *name*.

    Parameters
    ----------
    environment : Environment
        The host, for the state directory and the clock.
    name : str
        The stamp's file name.
    """
    environment.files.write_text(
        environment.paths.state_dir / name, f"{environment.now()}\n"
    )


def forget(environment: Environment, *names: str) -> None:
    """Remove stamps, whether or not they exist.

    Parameters
    ----------
    environment : Environment
        The host, for the state directory.
    *names : str
        The stamps' file names.
    """
    for name in names:
        environment.files.remove(environment.paths.state_dir / name)
