"""The runtime journal: what is in it, and shedding the oldest of it.

The runtime journal is the default journal's directory under ``/run/log/journal``,
named after the machine ID. Namespace journals live in sibling directories and
are not this script's concern: it neither counts their files, nor vacuums them,
nor expects a flush to remove them.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from journald_flush_host import FLUSH_TIMEOUT_SECONDS, vacuum_command

if typ.TYPE_CHECKING:
    from pathlib import Path

    from journald_flush_host import Environment
    from journald_flush_policy import Policy


def machine_directory(environment: Environment) -> Path:
    """Name the default journal's directory under the runtime root.

    journald keeps the default journal in a directory named after the machine
    ID. Namespace journals sit beside it in directories named
    ``<machine ID>.<namespace>``, and are no concern of this script.

    Parameters
    ----------
    environment : Environment
        The host.

    Returns
    -------
    Path
        The directory, which may not exist.
    """
    paths = environment.paths
    identifier = environment.files.read_text(paths.machine_id_file).strip()
    return paths.runtime_root / identifier


def journal_files(environment: Environment) -> list[Path]:
    """List the default journal's runtime files, active and archived.

    Parameters
    ----------
    environment : Environment
        The host.

    Returns
    -------
    list[Path]
        The files, sorted by name; none when the directory does not exist.
    """
    return environment.files.find(machine_directory(environment), "*.journal*")


def runtime_bytes(environment: Environment) -> int:
    """Sum the sizes of the runtime journal files.

    Parameters
    ----------
    environment : Environment
        The host.

    Returns
    -------
    int
        The total size in bytes.
    """
    return sum(environment.files.size(path) for path in journal_files(environment))


def unsheddable_bytes(environment: Environment) -> int:
    """Sum the sizes of the runtime files that a vacuum cannot delete.

    ``journalctl --vacuum-size`` removes archived files only. An archived file
    has an ``@`` in its name; the files journald is writing to do not.

    Parameters
    ----------
    environment : Environment
        The host.

    Returns
    -------
    int
        The total size of the active files in bytes.
    """
    return sum(
        environment.files.size(path)
        for path in journal_files(environment)
        if "@" not in path.name
    )


@dataclasses.dataclass(frozen=True, slots=True)
class Shed:
    """What a vacuum of the runtime journal did."""

    before: int
    after: int
    problem: str | None

    @property
    def lost(self) -> int:
        """The bytes deleted."""
        return max(self.before - self.after, 0)


def shed(environment: Environment, policy: Policy) -> Shed:
    """Delete the oldest archived runtime files down to the limit.

    Parameters
    ----------
    environment : Environment
        The host.
    policy : Policy
        The operator's limits.

    Returns
    -------
    Shed
        The size before and after, and what went wrong, if the vacuum failed.
    """
    before = runtime_bytes(environment)
    done = environment.runner(
        vacuum_command(machine_directory(environment), policy.max_runtime),
        FLUSH_TIMEOUT_SECONDS,
    )
    problem = None
    if done.returncode != 0:
        detail = (
            done.stderr or done.stdout
        ).strip() or f"exit status {done.returncode}"
        problem = f"journalctl --vacuum-size failed: {detail}"
    return Shed(before=before, after=runtime_bytes(environment), problem=problem)
