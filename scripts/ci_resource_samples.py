"""Readings of runner CPU, load, memory and disk, and their reduction.

The Molecule lane's scenarios are wait-heavy: they pull images, run DNF and
resolve uv environments, so a bound sized to the processor count can leave
cores idle while the lane's wall time is decided by waiting. Deciding the
worker bound needs evidence rather than a formula, and the evidence has to be
gathered while the work runs, because a reading taken either side of it shows
only the end state.

This module owns one reading and the reduction of a run's readings to the
figures a sizing decision needs. Its sources are injectable, so the reader can
be driven with controlled contents rather than whatever the host happens to
report. The lifecycle that drives it lives in :mod:`ci_resource_sampler`.
"""

from __future__ import annotations

import dataclasses
import itertools
import json
import os
import time
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "DEFAULT_INTERVAL_SECONDS",
    "Sample",
    "SamplerError",
    "Summary",
    "load_samples",
    "read_sample",
    "summarise",
]

DEFAULT_INTERVAL_SECONDS: typ.Final = 10.0
PROC_ROOT: typ.Final = Path("/proc")
BYTES_PER_GIBIBYTE: typ.Final = 1024**3
KIBIBYTES_PER_MEBIBYTE: typ.Final = 1024
# A window needs two cumulative readings before a share means anything.
MINIMUM_SAMPLES: typ.Final = 2


class SamplerError(RuntimeError):
    """The sampler could not read a required source or a recorded run."""


@dataclasses.dataclass(frozen=True, slots=True)
class Sample:
    """One reading of the runner's resources.

    Attributes
    ----------
    monotonic
        Seconds from an arbitrary origin, used to order samples and to derive
        the busy share between neighbouring ones.
    busy_jiffies
        Cumulative non-idle processor time from ``/proc/stat``. A share is
        meaningful only between two samples, so the cumulative counters are
        recorded rather than a rate.
    total_jiffies
        Cumulative processor time from ``/proc/stat``, idle included.
    load_one_minute
        The one-minute load average, which on a wait-heavy workload rises with
        blocked tasks as well as runnable ones.
    memory_available_mebibytes
        ``MemAvailable`` from ``/proc/meminfo``. Each Rocky container running
        DNF costs memory, so a worker bound is bounded by this as well as by
        processor time.
    disk_free_gibibytes
        Free space on the root filesystem. On the runner shapes in use this is
        single-digit gibibytes and is the binding constraint.
    """

    monotonic: float
    busy_jiffies: int
    total_jiffies: int
    load_one_minute: float
    memory_available_mebibytes: float
    disk_free_gibibytes: float

    def as_json(self) -> str:
        """Render the sample as one JSON object.

        Returns
        -------
        str
            A single-line JSON object, suitable for a JSON Lines file.
        """
        return json.dumps(dataclasses.asdict(self), sort_keys=True)


@dataclasses.dataclass(frozen=True, slots=True)
class Summary:
    """The figures a worker-bound decision is made from.

    Attributes
    ----------
    samples
        How many readings the summary covers. A summary over one reading can
        report no busy share at all, so the count is reported rather than
        implied.
    duration_seconds
        Elapsed time between the first and last reading.
    mean_busy_share
        Mean non-idle processor share across the whole window, as a fraction.
    peak_busy_share
        The highest share seen between two neighbouring readings.
    peak_load_one_minute
        The highest one-minute load average seen.
    minimum_memory_available_mebibytes
        The lowest ``MemAvailable`` seen.
    minimum_disk_free_gibibytes
        The lowest free space seen on the root filesystem.
    """

    samples: int
    duration_seconds: float
    mean_busy_share: float
    peak_busy_share: float
    peak_load_one_minute: float
    minimum_memory_available_mebibytes: float
    minimum_disk_free_gibibytes: float

    def as_text(self) -> str:
        """Render the summary as the lines a reviewer reads in the log.

        Returns
        -------
        str
            One ``name: value`` line per figure.
        """
        return "\n".join((
            f"samples: {self.samples}",
            f"duration seconds: {self.duration_seconds:.0f}",
            f"mean cpu busy share: {self.mean_busy_share:.3f}",
            f"peak cpu busy share: {self.peak_busy_share:.3f}",
            f"peak load 1m: {self.peak_load_one_minute:.2f}",
            f"min MemAvailable MiB: {self.minimum_memory_available_mebibytes:.0f}",
            f"min disk free GiB: {self.minimum_disk_free_gibibytes:.2f}",
        ))


def _read_processor_jiffies(proc_root: Path) -> tuple[int, int]:
    """Read the cumulative processor counters from ``/proc/stat``.

    Parameters
    ----------
    proc_root
        The ``/proc`` filesystem to read.

    Returns
    -------
    tuple[int, int]
        Busy and total jiffies. Idle and iowait both count as idle, because
        waiting on input or output is exactly the state this measurement
        exists to find.

    Raises
    ------
    SamplerError
        When the file declares no aggregate ``cpu`` line.
    """
    line = (proc_root / "stat").read_text(encoding="utf-8").splitlines()[0]
    fields = line.split()
    if not fields or fields[0] != "cpu":
        message = f"expected an aggregate cpu line, got {line!r}"
        raise SamplerError(message)
    values = [int(field) for field in fields[1:]]
    # Fields four and five are idle and iowait. Waiting on input or output is
    # exactly the state this measurement exists to find, so it counts as idle.
    idle = sum(values[3:5])
    return sum(values) - idle, sum(values)


def _read_load_one_minute(proc_root: Path) -> float:
    """Read the one-minute load average.

    Parameters
    ----------
    proc_root
        The ``/proc`` filesystem to read.

    Returns
    -------
    float
        The one-minute load average, which rises with blocked tasks as well
        as runnable ones.
    """
    return float((proc_root / "loadavg").read_text(encoding="utf-8").split()[0])


def _read_memory_available(proc_root: Path) -> float:
    """Read ``MemAvailable`` from ``/proc/meminfo``.

    Parameters
    ----------
    proc_root
        The ``/proc`` filesystem to read.

    Returns
    -------
    float
        Available memory in mebibytes.

    Raises
    ------
    SamplerError
        When the file declares no ``MemAvailable``, which a kernel older than
        3.14 does not.
    """
    for line in (proc_root / "meminfo").read_text(encoding="utf-8").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / KIBIBYTES_PER_MEBIBYTE
    message = "/proc/meminfo declares no MemAvailable"
    raise SamplerError(message)


def _read_disk_free(mount_point: Path) -> float:
    """Read free space on a mount point.

    Parameters
    ----------
    mount_point
        The filesystem to measure.

    Returns
    -------
    float
        Free space in gibibytes, as available to an unprivileged process.
    """
    statistics = os.statvfs(mount_point)
    return statistics.f_bavail * statistics.f_frsize / BYTES_PER_GIBIBYTE


def read_sample(proc_root: Path = PROC_ROOT, mount_point: Path = Path("/")) -> Sample:
    """Take one reading of the runner's resources.

    Parameters
    ----------
    proc_root
        The ``/proc`` filesystem to read. A caller supplies its own to drive
        the reader with controlled contents.
    mount_point
        The filesystem whose free space is recorded.

    Returns
    -------
    Sample
        The reading.

    """
    busy, total = _read_processor_jiffies(proc_root)
    return Sample(
        monotonic=time.monotonic(),
        busy_jiffies=busy,
        total_jiffies=total,
        load_one_minute=_read_load_one_minute(proc_root),
        memory_available_mebibytes=_read_memory_available(proc_root),
        disk_free_gibibytes=_read_disk_free(mount_point),
    )


def _busy_shares(samples: cabc.Sequence[Sample]) -> list[float]:
    """Derive the busy share between each neighbouring pair of samples.

    Parameters
    ----------
    samples
        Every reading taken during the run, in order.

    Returns
    -------
    list[float]
        One share per pair whose counters advanced. A pair that did not
        advance contributes nothing rather than a zero, which would drag the
        mean towards an idle reading the run never had.
    """
    shares: list[float] = []
    for earlier, later in itertools.pairwise(samples):
        elapsed = later.total_jiffies - earlier.total_jiffies
        if elapsed <= 0:
            continue
        shares.append((later.busy_jiffies - earlier.busy_jiffies) / elapsed)
    return shares


def summarise(samples: cabc.Sequence[Sample]) -> Summary:
    """Reduce a run's samples to the figures a sizing decision needs.

    Parameters
    ----------
    samples
        Every reading taken during the run, in order.

    Returns
    -------
    Summary
        The reduced figures.

    Raises
    ------
    SamplerError
        When there are too few samples to describe a window, which is a
        collection failure rather than an idle run and must not read as one.
    """
    if len(samples) < MINIMUM_SAMPLES:
        message = f"a summary needs at least two samples, got {len(samples)}"
        raise SamplerError(message)
    shares = _busy_shares(samples)
    if not shares:
        message = "no sample pair advanced the processor counters"
        raise SamplerError(message)
    return Summary(
        samples=len(samples),
        duration_seconds=samples[-1].monotonic - samples[0].monotonic,
        mean_busy_share=sum(shares) / len(shares),
        peak_busy_share=max(shares),
        peak_load_one_minute=max(sample.load_one_minute for sample in samples),
        minimum_memory_available_mebibytes=min(
            sample.memory_available_mebibytes for sample in samples
        ),
        minimum_disk_free_gibibytes=min(
            sample.disk_free_gibibytes for sample in samples
        ),
    )


def load_samples(path: Path) -> list[Sample]:
    """Read a JSON Lines sample file.

    Parameters
    ----------
    path
        The file ``run`` wrote.

    Returns
    -------
    list[Sample]
        Every recorded sample, in file order.

    Raises
    ------
    SamplerError
        When the file is absent or a line is not a sample.
    """
    if not path.exists():
        message = f"no sample file at {path}"
        raise SamplerError(message)
    samples: list[Sample] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            samples.append(Sample(**json.loads(line)))
        except (TypeError, ValueError) as error:
            message = f"{path}:{number} is not a sample: {error}"
            raise SamplerError(message) from error
    return samples
