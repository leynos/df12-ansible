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

    from journald_flush_host import Environment, Paths
    from journald_flush_policy import Policy


def journal_files(paths: Paths) -> list[Path]:
    """List the default journal's runtime files, active and archived.

    Parameters
    ----------
    paths : Paths
        The host's locations.

    Returns
    -------
    list[Path]
        The files, sorted by name; none when the directory does not exist.
    """
    directory = paths.machine_directory()
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.glob("*.journal*") if p.is_file())


def runtime_bytes(paths: Paths) -> int:
    """Sum the sizes of the runtime journal files.

    Parameters
    ----------
    paths : Paths
        The host's locations.

    Returns
    -------
    int
        The total size in bytes.
    """
    return sum(path.stat().st_size for path in journal_files(paths))


def unsheddable_bytes(paths: Paths) -> int:
    """Sum the sizes of the runtime files that a vacuum cannot delete.

    ``journalctl --vacuum-size`` removes archived files only. An archived file
    has an ``@`` in its name; the files journald is writing to do not.

    Parameters
    ----------
    paths : Paths
        The host's locations.

    Returns
    -------
    int
        The total size of the active files in bytes.
    """
    return sum(p.stat().st_size for p in journal_files(paths) if "@" not in p.name)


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
    paths = environment.paths
    before = runtime_bytes(paths)
    done = environment.runner(
        vacuum_command(paths.machine_directory(), policy.max_runtime),
        FLUSH_TIMEOUT_SECONDS,
    )
    problem = None
    if done.returncode != 0:
        detail = (
            done.stderr or done.stdout
        ).strip() or f"exit status {done.returncode}"
        problem = f"journalctl --vacuum-size failed: {detail}"
    return Shed(before=before, after=runtime_bytes(paths), problem=problem)
