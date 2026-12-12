"""Observe the environment a probe runs inside, then record what it saw.

A probe has two jobs that are easy to tangle: reading the world -- the clock,
the running interpreter, the installed metadata, the committed project, and
the banners its programs print -- and turning those readings into the journal
record a summary later renders. Kept together, the record could only be tested
by running the real environment and could never be reproduced from a fixed set
of readings.

So the two are separate. :func:`observe` is the only step that reads anything,
and every reading it takes goes through a :class:`ProbeSources`, which a caller
may replace whole. :func:`build_probe_record` is pure: the same
:class:`ProbeObservation` always yields the same record. :func:`probe_record`
composes the two under the real sources, which is all the reporter needs.

The readings themselves and the comparisons over them -- ``fingerprint``,
``lock_agreement`` and the installed-distribution reader -- live in
:mod:`molecule_toolchain_probe`.
"""

from __future__ import annotations

import platform
import sys
import time
import typing as typ

from molecule_toolchain_probe import (
    DistributionReading,
    LockAgreement,
    ProbeSubject,
    fingerprint,
    installed_readings,
    lock_agreement,
)
from molecule_toolchain_project import file_digest
from molecule_toolchain_versions import program_readings, version_command

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

__all__ = [
    "DEFAULT_SOURCES",
    "ProbeObservation",
    "ProbeSources",
    "build_probe_record",
    "observe",
    "probe_record",
]


def _project_record(project: Path, extra: str | None) -> dict[str, typ.Any]:
    """Describe the committed resolution a probe was launched through.

    Returns
    -------
    dict[str, Any]
        The project's absolute path, its manifest and lock digests, and the
        driver extra it was selected with. The extra is recorded because the
        extras are mutually exclusive, so its name is the only record of which
        OCI driver this resolution was built for.
    """
    return {
        "path": str(project.resolve()),
        "manifest": file_digest(project / "pyproject.toml"),
        "lock": file_digest(project / "uv.lock"),
        "extra": extra,
    }


def _running_python() -> dict[str, str]:
    """Return the interpreter this process is running under.

    Returns
    -------
    dict[str, str]
        The interpreter's version, executable path and installation prefix.
    """
    return {
        "version": platform.python_version(),
        "executable": sys.executable,
        "prefix": sys.prefix,
    }


class ProbeSources(typ.NamedTuple):
    """The collaborators a probe reads its environment through.

    Each one touches the world: the clock, the interpreter, the installed
    metadata, the processes that print a program's banner, and the committed
    project's files. Naming them together lets a caller substitute every
    reading at once, so a test can pin the whole observation without patching
    module globals or writing a project to disk.
    """

    clock: cabc.Callable[[], float]
    python: cabc.Callable[[], dict[str, str]]
    distributions: cabc.Callable[[], list[DistributionReading]]
    programs: cabc.Callable[[cabc.Sequence[str]], list[dict[str, typ.Any]]]
    command: cabc.Callable[[cabc.Sequence[str]], dict[str, typ.Any]]
    project: cabc.Callable[[Path, str | None], dict[str, typ.Any]]
    agreement: cabc.Callable[[Path, cabc.Sequence[DistributionReading]], LockAgreement]


DEFAULT_SOURCES: typ.Final = ProbeSources(
    clock=time.time,
    python=_running_python,
    distributions=installed_readings,
    programs=program_readings,
    command=version_command,
    project=_project_record,
    agreement=lock_agreement,
)


class ProbeObservation(typ.NamedTuple):
    """Everything a probe read from its environment, before any record exists.

    Attributes
    ----------
    started, finished
        The clock readings either side of the observation.
    python
        The running interpreter's version, executable and prefix.
    programs
        One reading per requested program, from ``molecule_toolchain_versions``.
    command
        The version command's reading, or ``None`` when none was requested.
    readings
        Every installed distribution, normalized and sorted.
    project
        The project's path, digests and extra, or ``None`` when no project was
        named.
    agreement
        The installed set compared with the project's lock, or ``None``.
    """

    started: float
    finished: float
    python: dict[str, str]
    programs: list[dict[str, typ.Any]]
    command: dict[str, typ.Any] | None
    readings: tuple[DistributionReading, ...]
    project: dict[str, typ.Any] | None
    agreement: LockAgreement | None


def observe(
    *,
    project: Path | None,
    extra: str | None,
    subject: ProbeSubject,
    sources: ProbeSources = DEFAULT_SOURCES,
) -> ProbeObservation:
    """Read the environment this process is running inside.

    This is the only probe step that touches the world, and every reading it
    takes goes through ``sources``, the committed project's files and lock
    included: comparing against the lock is a reading of the project, not a
    computation over values already in hand.

    Parameters
    ----------
    project
        The toolchain project the process was launched through, when known.
    extra
        The driver extra the project was selected with, if any.
    subject
        Which executables to resolve and which command to run for its own
        version output.
    sources
        The clock, interpreter, metadata and process readers to use.

    Returns
    -------
    ProbeObservation
        The readings, bracketed by the clock readings either side of them.
    """
    started = sources.clock()
    readings = tuple(sources.distributions())
    return ProbeObservation(
        started=started,
        python=sources.python(),
        programs=sources.programs(subject.programs),
        command=sources.command(subject.command) if subject.command else None,
        readings=readings,
        project=None if project is None else sources.project(project, extra),
        agreement=None if project is None else sources.agreement(project, readings),
        finished=sources.clock(),
    )


def build_probe_record(
    label: str, observation: ProbeObservation, limit: int
) -> dict[str, typ.Any]:
    """Build the journal record for one observation, touching nothing.

    Parameters
    ----------
    label
        Which command the record describes, for example ``molecule``.
    observation
        The readings ``observe`` took.
    limit
        How many distributions to list; the fingerprint and the count always
        cover the whole set.

    Returns
    -------
    dict[str, Any]
        A JSON-serializable record. The same observation always yields the
        same record.
    """
    readings = observation.readings
    record: dict[str, typ.Any] = {
        "kind": "probe",
        "context": label,
        "started": observation.started,
        "python": dict(observation.python),
        "programs": list(observation.programs),
        "command": observation.command,
        "packages": [reading._asdict() for reading in readings[:limit]],
        "fingerprint": fingerprint(readings),
        "package_count": len(readings),
    }
    if observation.project is not None:
        record["project"] = dict(observation.project)
    if observation.agreement is not None:
        agreement = observation.agreement
        record["lock_agreement"] = {
            "ok": agreement.ok,
            "checked": agreement.checked,
            "missing": list(agreement.missing),
            "mismatched": list(agreement.mismatched),
        }
    record["finished"] = observation.finished
    return record


def probe_record(
    *,
    label: str,
    project: Path | None,
    extra: str | None,
    subject: ProbeSubject,
) -> dict[str, typ.Any]:
    """Describe the environment this process is running inside.

    The composition of :func:`observe` and :func:`build_probe_record` under
    the real sources, for callers that only want the record.

    Parameters
    ----------
    label
        Which command the record describes, for example ``molecule``.
    project
        The toolchain project the process was launched through, when the
        caller knows it. Its manifest and lock digests are recorded beside the
        versions so a reader can tell which committed resolution produced
        them.
    extra
        The driver extra the project was selected with, if any.
    subject
        Which executables to resolve, which command to run for its own version
        output, and how many distributions to list. Each program is reported
        with the absolute path ``shutil.which`` returns here, which is the path
        a scenario recipe would actually launch rather than the runner's.

    Returns
    -------
    dict[str, Any]
        A JSON-serializable record of the running environment.
    """
    observation = observe(project=project, extra=extra, subject=subject)
    return build_probe_record(label, observation, subject.limit)
