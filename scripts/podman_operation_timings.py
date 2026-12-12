#!/usr/bin/env python3
"""Reduce a run's recorded call times to one duration per operation.

The mount decision weighs one operation against another: how long the futile
`mount` probes cost against how long the `podman cp` fallback they precede
takes. A single duration combined across every operation cannot answer that,
because the copies dominate it and the probes are the figure the decision is
actually about. This module keeps them apart, and keeps the refused half of
`mount` apart from the rest of it, since a probe that fails is the one whose
cost the materiality test weighs.

Each group reports a total and a median. Both are wanted: a handful of slow
copies and a uniform trickle of slow probes can share a total and have entirely
different causes. A group in which no call reported a time reports no duration
at all, which is not the same finding as a total of zero — the wrapper omits a
time it could not read, and a zero there would read as an instant.
"""

from __future__ import annotations

import dataclasses
import statistics
import typing as typ

from podman_operation_report import as_json
from podman_trace_records import NAMED_SUBCOMMANDS, TraceRecord

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "OPERATIONS",
    "Duration",
    "durations_by_operation",
    "failed_mount_duration",
]

# The operations a duration is reported for, in the order the summary table
# reads. The first three are counted in their own right by the trace's own
# vocabulary; `other` is everything else the wrapper intercepted.
OPERATIONS: typ.Final = ("mount", "cp", "exec", "other")


@dataclasses.dataclass(frozen=True, slots=True)
class Duration:
    """One operation group's elapsed time.

    Attributes
    ----------
    count
        How many calls contributed a time. A call whose time the wrapper could
        not read contributes to no figure here, so this can be lower than the
        group's call count.
    total_ms
        Summed elapsed time, or ``None`` when no call reported one.
    median_ms
        Median elapsed time, or ``None`` for the same reason.
    """

    count: int
    total_ms: int | None
    median_ms: float | None


def _operation(row: TraceRecord) -> str:
    """Return the operation a record's time belongs to.

    Returns
    -------
    str
        The record's own subcommand when it is one this investigation names,
        and ``"other"`` otherwise, so every call is accounted for by exactly one
        group rather than being dropped for having an unexpected name.
    """
    return row.subcommand if row.subcommand in NAMED_SUBCOMMANDS else "other"


def _duration(records: cabc.Sequence[TraceRecord]) -> Duration:
    """Reduce one group of calls to its elapsed-time figures.

    Returns
    -------
    Duration
        The group's count, total and median, with the two timings left unstated
        when no call in the group reported an elapsed time. A group that ran
        nothing is a real answer and is recorded as a zero count, not omitted.
    """
    times = [row.elapsed_ms for row in records if row.elapsed_ms is not None]
    if not times:
        return Duration(count=0, total_ms=None, median_ms=None)
    return Duration(
        count=len(times),
        total_ms=sum(times),
        median_ms=statistics.median(times),
    )


def durations_by_operation(
    records: cabc.Sequence[TraceRecord],
) -> dict[str, dict[str, object]]:
    """Reduce a run's calls to one duration per operation.

    Parameters
    ----------
    records
        Every recorded call in the group being reduced.

    Returns
    -------
    dict[str, dict[str, object]]
        One entry per :data:`OPERATIONS` name, each holding that operation's
        count, total and median. Every operation is present, so a reader does
        not have to tell "no calls" from "not reported".
    """
    return {
        operation: as_json(
            _duration([row for row in records if _operation(row) == operation])
        )
        for operation in OPERATIONS
    }


def failed_mount_duration(
    records: cabc.Sequence[TraceRecord],
) -> dict[str, object]:
    """Reduce the refused mount probes to their elapsed-time figures.

    This is the cost the materiality test weighs, so it is reported on its own
    rather than left to be read as the `mount` entry's total. A probe that
    succeeded is excluded: it means the fast path works, and its time is not
    what a decision would recover.

    Parameters
    ----------
    records
        Every recorded call in the group being reduced.

    Returns
    -------
    dict[str, object]
        The refused probes' count, total and median. Always present: with no
        refused probe it carries ``count = 0`` and ``None`` timings, which is
        itself the finding that the fast path works.
    """
    return as_json(
        _duration([
            row for row in records if row.subcommand == "mount" and not row.succeeded
        ])
    )
