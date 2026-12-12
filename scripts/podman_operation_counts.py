#!/usr/bin/env python3
"""Count a run's recorded `podman` operations by outcome and direction.

The counts are the figures the mount decision reads, and the same arithmetic
answers for one scenario as for the whole run, so the model and its
computation live together rather than beside the reduction that consumes
them. It sits with :mod:`podman_operation_timings` and
:mod:`podman_operation_report`, each owning one facet of the same
measurement.

Timings are summed and medianed here as well as counted, because a count
without its cost would not answer the question being asked: whether the
doomed mount probes are worth removing.
"""

from __future__ import annotations

import dataclasses
import statistics
import typing as typ

from podman_operation_timings import durations_by_operation, failed_mount_duration
from podman_trace_records import NAMED_SUBCOMMANDS, TraceRecord

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = ["OperationCounts", "counts_for"]


@dataclasses.dataclass(frozen=True, slots=True)
class OperationCounts:
    """One scenario's, or one run's, operation breakdown.

    Attributes
    ----------
    mounts_failed
        Mounts that were attempted and refused. These are the probes whose cost
        a decision weighs.
    mounts_succeeded
        Mounts that worked, after which the mount fast path is live and must
        not be disabled.
    copies_to_container
        Copies carrying data into a container, which is a `put_file`.
    copies_from_container
        Copies carrying data out, which is a `fetch_file`.
    executions
        `exec` calls, which is how the connection plugin runs a command.
    other
        Every other call, including the probe for the container's identity.
    total_duration_ms
        Summed elapsed time across every operation, or ``None`` when no call
        reported one. It is the whole group's cost, so a reader weighing one
        operation against another wants :attr:`by_operation` instead.
    median_duration_ms
        Median elapsed time across every operation, or ``None`` for the same
        reason.
    by_operation
        One count, total and median per operation, so the futile `mount` probes
        can be weighed against the `cp` fallback they precede without the
        copies' share of the whole hiding them.
    failed_mount
        The refused mount probes' own count, total and median, which is the
        cost the materiality test weighs.
    """

    mounts_failed: int
    mounts_succeeded: int
    copies_to_container: int
    copies_from_container: int
    executions: int
    other: int
    total_duration_ms: int | None
    median_duration_ms: float | None
    by_operation: dict[str, dict[str, object]] = dataclasses.field(default_factory=dict)
    failed_mount: dict[str, object] = dataclasses.field(default_factory=dict)


def _tally(
    records: cabc.Sequence[TraceRecord],
    *,
    subcommand: str,
    direction: str | None = None,
    succeeded: bool | None = None,
) -> int:
    """Count the records carrying one subcommand and outcome.

    Parameters
    ----------
    records
        The group to count within.
    subcommand
        The subcommand a record must carry, such as ``cp``.
    direction
        When given, the copy direction a record must also carry.
    succeeded
        When given, the outcome a record must also carry.

    Returns
    -------
    int
        How many records matched every criterion given. An unset criterion
        does not narrow the count.
    """
    return sum(
        1
        for row in records
        if row.subcommand == subcommand
        and (direction is None or row.direction == direction)
        and (succeeded is None or row.succeeded is succeeded)
    )


def counts_for(records: cabc.Sequence[TraceRecord]) -> OperationCounts:
    """Reduce one group of records to its breakdown.

    Parameters
    ----------
    records
        The group to reduce, which may be empty.

    Returns
    -------
    OperationCounts
        The group's counts and timings. Timings are ``None`` when no record in
        the group reported one, which is not the same finding as zero.
    """
    durations = [row.elapsed_ms for row in records if row.elapsed_ms is not None]
    return OperationCounts(
        mounts_failed=_tally(records, subcommand="mount", succeeded=False),
        mounts_succeeded=_tally(records, subcommand="mount", succeeded=True),
        copies_to_container=_tally(records, subcommand="cp", direction="to_container"),
        copies_from_container=_tally(
            records, subcommand="cp", direction="from_container"
        ),
        executions=_tally(records, subcommand="exec"),
        other=sum(1 for row in records if row.subcommand not in NAMED_SUBCOMMANDS),
        total_duration_ms=sum(durations) if durations else None,
        median_duration_ms=statistics.median(durations) if durations else None,
        by_operation=durations_by_operation(records),
        failed_mount=failed_mount_duration(records),
    )
