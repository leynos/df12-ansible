"""Describe the environment a gate command actually ran inside.

The gate's version evidence has to describe the commands that really run. A
report produced by asking the runner's ``PATH`` answers a different question:
it describes whatever interpreter happens to be first on ``PATH`` rather than
the one a scenario recipe launches. Nothing here reports a version it did not
read from inside the environment under test, and every reading carries the
interpreter, program path and command output it came from, which is what makes
a record checkable after the fact.

This module holds the readings and the comparisons over them. Taking the
readings and assembling them into a journal record is
:mod:`molecule_toolchain_observation`'s job, which keeps everything that
touches the clock, the interpreter or a subprocess in one place. Program and
command banners come from :mod:`molecule_toolchain_versions`, which runs each
one here rather than resolving it from the runner's ``PATH``: a banner is only
evidence about this environment when it is produced inside it.

That distinction matters most for the two things that change without a commit:
a transitive Python dependency a widening range admits, and a system
executable the image or host updates underneath the repository. The lock stops
the first; :func:`fingerprint` recorded beside the run makes the second
visible.

The fingerprint identifies the resolved version set as a whole, so two runs
that resolved the same libraries agree even if their locks were regenerated,
and two runs that differ anywhere disagree. It is computed from the sorted
``name==version`` pairs rather than from the lock's bytes: the question it
answers is "were these the same libraries", not "were these the same files".
The project's own digests are recorded beside it by the caller, because those
answer the other question — whether two runs were driven by the same committed
resolution.

A probe never fails because one tool misbehaved. A command that cannot be
executed is recorded as such, so the probe still produces a usable record on a
host where one program in the set is misbehaving, and the reader can see which
reading is missing rather than losing the whole journal entry.
"""

from __future__ import annotations

import hashlib
import importlib.metadata as importlib_metadata
import json
import os
import typing as typ
from pathlib import Path

from molecule_toolchain_project import (
    DIGEST_SIZE,
    load_project,
    locked_versions,
    normalize_name,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "DistributionReading",
    "LockAgreement",
    "ProbeSubject",
    "emit",
    "fingerprint",
    "installed_readings",
    "lock_agreement",
]


class DistributionReading(typ.NamedTuple):
    """One installed distribution, as the environment itself reports it.

    ``name`` is stored in the PEP 503 normalized form — lower-cased with runs
    of ``-``, ``_`` and ``.`` collapsed to a single ``-``. Metadata spells the
    same project inconsistently across sources, and a lock records the name as
    the index published it, so an unnormalized comparison reports ``PyYAML``
    as absent from a lock that names ``pyyaml``.
    """

    name: str
    version: str


class ProbeSubject(typ.NamedTuple):
    """Which readings a probe should take from the environment it runs in."""

    programs: cabc.Sequence[str]
    command: cabc.Sequence[str]
    limit: int


class LockAgreement(typ.NamedTuple):
    """How an installed version set compares with the lock beside the run.

    A probe answers *what is installed here*, which is not the same question as
    *did this come from the lock*. A run through the wrong project, an
    environment a previous sync left behind, or a hand-added package all report
    a coherent environment that the lock never described. The two questions are
    recorded separately rather than collapsed, because either half alone is
    satisfiable by a run that is wrong in the other.
    """

    checked: int
    missing: tuple[str, ...]
    mismatched: tuple[str, ...]

    @property
    def ok(self) -> bool:
        """Whether every installed distribution matched the lock exactly."""
        return not self.missing and not self.mismatched


def fingerprint(readings: cabc.Iterable[DistributionReading]) -> str:
    """Return a short, stable identifier for a resolved version set.

    Parameters
    ----------
    readings
        The distributions whose versions identify the environment.

    Returns
    -------
    str
        A hex digest over the sorted ``name==version`` pairs. Ordering is
        removed so two environments that resolved the same libraries agree,
        and any difference in either half changes the digest.
    """
    pairs = sorted(
        f"{normalize_name(reading.name)}=={reading.version}" for reading in readings
    )
    digest = hashlib.blake2b("\n".join(pairs).encode("utf-8"), digest_size=DIGEST_SIZE)
    return digest.hexdigest()


def installed_readings() -> list[DistributionReading]:
    """Return the installed distributions, in a stable order.

    Returns
    -------
    list[DistributionReading]
        Sorted ``name``/``version`` pairs read from the running interpreter,
        with each name normalized so it can be compared against a lock.
    """
    readings = {
        normalize_name(distribution.metadata["Name"]): distribution.version
        for distribution in importlib_metadata.distributions()
        if distribution.metadata["Name"]
    }
    return [
        DistributionReading(name=name, version=version)
        for name, version in sorted(readings.items())
    ]


def lock_agreement(
    project: Path, readings: cabc.Iterable[DistributionReading]
) -> LockAgreement:
    """Compare the installed distributions against the project's lock.

    A uv lock carries every version any supported platform could resolve, so
    absence is ordinary: a distribution listed for another interpreter or
    another driver extra is not installed here and must not be reported. The
    two directions that do matter are kept apart. A distribution present under
    a name the lock does not know at all is *missing* from the lock, and one
    whose version differs is *mismatched*; only the second is what a stale sync
    produces, and naming them together would make a genuinely unknown package
    look like a version bump.

    Names are compared in their normalized form on both sides, because the lock
    and the installed metadata may spell one project differently. The readings
    are expected to arrive normalized already; normalizing again here costs
    nothing and keeps the comparison correct for a caller that did not.

    Parameters
    ----------
    project
        The toolchain project whose lock should describe the environment.
    readings
        The installed distributions, as the running interpreter reports them.

    Returns
    -------
    LockAgreement
        How many readings were compared, the names absent from the lock, and
        the ``installed!=locked`` pairs, each sorted so two runs agree.

    Notes
    -----
    An unreadable project or lock propagates the error ``load_project`` raises
    rather than being rendered as a mismatch: an unreadable lock is not
    evidence about the environment.
    """
    versions = locked_versions(load_project(project))
    missing: list[str] = []
    mismatched: list[str] = []
    checked = 0
    for reading in readings:
        checked += 1
        name = normalize_name(reading.name)
        locked = versions.get(name)
        if locked is None:
            missing.append(name)
        elif locked != reading.version:
            mismatched.append(f"{name} {reading.version}!={locked}")
    return LockAgreement(
        checked=checked,
        missing=tuple(sorted(missing)),
        mismatched=tuple(sorted(mismatched)),
    )


def emit(record: dict[str, typ.Any]) -> None:
    """Write one record as a JSON line, or drop it when no consumer is attached.

    The destination's parent directory is created on demand. CI points the
    journal at the run's retained log directory, and the reporter runs before
    the first command that would otherwise create it, so requiring the
    directory to pre-exist would turn evidence collection into a failure of
    the gate it describes. This mirrors ``ci_resource_sampler``, which creates
    the same directory for the same reason.
    """
    destination = os.environ.get("MOLECULE_TOOLCHAIN_REPORT")
    if not destination:
        return
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as stream:
        stream.write(line)
