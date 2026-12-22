"""Queries and the failure path: observe the host and report a failure.

``journald_flush_policy`` decides; this module gathers the observation the
decision needs and records a failure. The flush itself is in
``journald_flush_apply``. Commands, files and the clock come from the
``Environment``.
"""

from __future__ import annotations

from journald_flush_host import (
    ERROR,
    QUERY_TIMEOUT_SECONDS,
    Completed,
    Environment,
    unit_property_command,
)
from journald_flush_policy import Observation, Settings
from journald_flush_runtime import runtime_bytes, unsheddable_bytes
from journald_flush_store import read_stamp, write_stamp


def query(environment: Environment, argv: list[str]) -> Completed:
    """Run a short query command.

    Parameters
    ----------
    environment : Environment
        The host.
    argv : list[str]
        The command and its arguments.

    Returns
    -------
    Completed
        The command's outcome.
    """
    return environment.runner(argv, QUERY_TIMEOUT_SECONDS)


def unit_property(environment: Environment, unit: str, name: str) -> str:
    """Read one property of a unit.

    Parameters
    ----------
    environment : Environment
        The host.
    unit : str
        The unit's name.
    name : str
        The property.

    Returns
    -------
    str
        The property's value, or an empty string when it cannot be read.
    """
    done = query(environment, unit_property_command(unit, name))
    return done.stdout.strip() if done.returncode == 0 else ""


def fail(environment: Environment, text: str) -> int:
    """Log a failure, start the back-off and return the failing exit status.

    A state directory that cannot be written is reported too, and does not
    hide the failure itself.

    Parameters
    ----------
    environment : Environment
        The host.
    text : str
        What went wrong.

    Returns
    -------
    int
        Always 1.
    """
    environment.emit(ERROR, f"FAILED: {text}")
    try:
        write_stamp(environment, "failed")
    except OSError as error:
        environment.emit(
            ERROR,
            f"FAILED: cannot record the failure, so there is no back-off: {error}",
        )
    return 1


def observe(
    environment: Environment, settings: Settings, boot_flush: str
) -> Observation:
    """Gather the observation the decision needs, changing nothing.

    Parameters
    ----------
    environment : Environment
        The host.
    settings : Settings
        journald's effective settings.
    boot_flush : str
        The state of the boot-time flush service.

    Returns
    -------
    Observation
        The state of the host.
    """
    paths, files = environment.paths, environment.files
    failed_at = read_stamp(files, paths.state_dir / "failed")
    room_at = read_stamp(files, paths.state_dir / "room")
    free, _ = environment.free_space(paths.persistent_dir)
    return Observation(
        storage=settings.storage,
        journal_dir_exists=files.is_dir(paths.persistent_dir),
        flushed=files.exists(paths.flag),
        runtime_bytes=runtime_bytes(environment),
        free=free,
        keep_free=settings.keep_free,
        file_size=settings.file_size,
        boot_flush=boot_flush,
        failure_age=None if failed_at is None else environment.now() - failed_at,
        waiting_noted=files.exists(paths.state_dir / "waiting"),
        room_age=None if room_at is None else environment.now() - room_at,
        unsheddable_bytes=unsheddable_bytes(environment),
    )
