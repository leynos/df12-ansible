"""Unit tests for reducing call times to one duration per operation.

The decision this supports is a comparison — the futile `mount` probes against
the `cp` fallback they precede — so what is pinned here is that each group is
reduced from its own calls and from nothing else. A combined figure would pass
every assertion in this file while answering the wrong question, which is why
each test gives the operations deliberately different durations.
"""

from __future__ import annotations

import dataclasses
import statistics
import typing as typ

import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from podman_operation_report import as_json
from podman_operation_timings import (
    OPERATIONS,
    Duration,
    durations_by_operation,
    failed_mount_duration,
)
from podman_trace_records import NAMED_SUBCOMMANDS, SUBCOMMANDS, TraceRecord

# A timed, successful call. Each test changes only the fields it is about.
TIMED_RECORD = TraceRecord(
    subcommand="mount",
    direction="none",
    scenario="ci-1-1-s01",
    status=0,
    elapsed_ms=5,
)


def _record(subcommand: str, **fields: object) -> TraceRecord:
    """Build a record directly, for the reduction tests."""
    return dataclasses.replace(TIMED_RECORD, subcommand=subcommand, **fields)


# The wrapper's own subcommand tokens, so every group the reduction names is
# reachable, including `other`, where the unnamed subcommands land.
SUBCOMMAND_TOKENS = st.sampled_from(SUBCOMMANDS)
# A time the wrapper could not read is one of its real outcomes, so it is
# generated beside the readable ones rather than assumed away.
ELAPSED_TIMES = st.one_of(st.none(), st.integers(min_value=0, max_value=10**6))
TRACE_RECORDS = st.builds(_record, SUBCOMMAND_TOKENS, elapsed_ms=ELAPSED_TIMES)
TRACE_RUNS = st.lists(TRACE_RECORDS, max_size=8)


def _group_of(subcommand: str) -> str:
    """Return the group the reduction is specified to file *subcommand* under."""
    return subcommand if subcommand in NAMED_SUBCOMMANDS else "other"


def _count(group: dict[str, object]) -> int:
    """Return one reported group's call count as the number it is."""
    return typ.cast("int", group["count"])


@st.composite
def _reordered_runs(draw: st.DrawFn) -> tuple[list[TraceRecord], list[TraceRecord]]:
    """Generate a trace and the same calls read in a different order."""
    records = draw(TRACE_RUNS)
    return records, draw(st.permutations(records))


class TestDurationsByOperation:
    """One duration per operation, each from that operation's own calls."""

    def test_each_operation_reports_its_own_total(self) -> None:
        """A combined figure would hide a cheap operation beside an expensive one."""
        groups = durations_by_operation([
            _record("mount", elapsed_ms=10),
            _record("cp", elapsed_ms=100),
            _record("exec", elapsed_ms=1000),
        ])
        assert groups["mount"]["total_ms"] == 10, "mount must total its own calls"
        assert groups["cp"]["total_ms"] == 100, "cp must total its own calls"
        assert groups["exec"]["total_ms"] == 1000, "exec must total its own calls"

    def test_each_operation_reports_its_own_median(self) -> None:
        """A handful of slow copies and a trickle of slow probes share a total."""
        groups = durations_by_operation([
            _record("cp", elapsed_ms=100),
            _record("cp", elapsed_ms=300),
            _record("exec", elapsed_ms=50),
        ])
        assert groups["cp"]["median_ms"] == pytest.approx(200.0), (
            "cp must take its own median"
        )
        assert groups["exec"]["median_ms"] == pytest.approx(50.0), (
            "exec must take its own median"
        )

    def test_every_operation_is_present_when_absent(self) -> None:
        """`no calls` must be readable, rather than a missing key."""
        groups = durations_by_operation([])
        assert set(groups) == set(OPERATIONS), (
            "every operation must be reported, so an absent one reads as none"
        )
        assert groups["mount"]["count"] == 0, "an untraced operation has no calls"
        assert groups["mount"]["total_ms"] is None, (
            "an untraced operation has no total, which is not a total of zero"
        )

    def test_unnamed_subcommands_are_timed_as_other(self) -> None:
        """`unmount` and the bare-name probes cost time too, so it is counted."""
        groups = durations_by_operation([
            _record("unmount", elapsed_ms=7),
            _record("other", elapsed_ms=11),
        ])
        assert groups["other"]["count"] == 2, "unmount must be timed as other"
        assert groups["other"]["total_ms"] == 18, "other must total both calls"
        assert groups["mount"]["count"] == 0, (
            "a bare-name probe must not be timed as a mount"
        )

    def test_untimed_calls_are_excluded_from_their_group(self) -> None:
        """An unreadable time must not be counted as an instant."""
        groups = durations_by_operation([
            _record("mount", elapsed_ms=20),
            _record("mount", elapsed_ms=None),
        ])
        assert groups["mount"]["count"] == 1, "an untimed call must not be counted"
        assert groups["mount"]["total_ms"] == 20, (
            "an untimed call must not draw the total towards zero"
        )

    def test_durations_render_as_a_mapping(self) -> None:
        """The summary file's shape is the as_json mapping, not a repr."""
        rendered = as_json(Duration(count=1, total_ms=5, median_ms=5.0))
        assert rendered == {"count": 1, "total_ms": 5, "median_ms": 5.0}, (
            "the duration must render as a plain mapping for the summary file"
        )


class TestFailedMountDuration:
    """The refused probes' own cost, which is what a decision would recover."""

    def test_refused_probes_are_timed_apart_from_the_rest(self) -> None:
        """A working fast path's time is not what a decision would recover."""
        records = [
            _record("mount", status=125, elapsed_ms=100),
            _record("mount", status=125, elapsed_ms=200),
            _record("mount", status=0, elapsed_ms=1),
        ]
        failed = failed_mount_duration(records)
        assert failed["count"] == 2, "only the refused probes belong here"
        assert failed["total_ms"] == 300, "the refused probes' own time must be kept"
        assert failed["median_ms"] == pytest.approx(150.0), (
            "the refused probes' own median must be kept"
        )

    def test_a_working_fast_path_reports_no_refused_time(self) -> None:
        """A successful probe is the finding that there is nothing to recover."""
        failed = failed_mount_duration([_record("mount", status=0, elapsed_ms=1)])
        assert failed["count"] == 0, "a successful probe is not a refused one"
        assert failed["total_ms"] is None, (
            "with nothing refused there is no refused time to report"
        )

    def test_copies_are_not_counted_as_refused_probes(self) -> None:
        """A failed copy is not a failed mount, and must not be weighed as one."""
        failed = failed_mount_duration([_record("cp", status=125, elapsed_ms=100)])
        assert failed["count"] == 0, "a failed copy must not count as a failed mount"


class TestReductionProperties:
    """What the reduction must satisfy whatever calls a run happened to make.

    The examples above pin the shapes this investigation meets; these pin the
    accounting. A reduction can pass every example and still lose a call, drop
    a call into the wrong group, or answer differently when two scenarios
    interleave their writes, so the generator explores the whole arrangement —
    empty, untimed, unnamed and reordered — rather than the three or four calls
    a handwritten case names.
    """

    @given(records=TRACE_RUNS)
    @example(records=[])
    def test_every_timed_call_is_counted_exactly_once(
        self, records: list[TraceRecord]
    ) -> None:
        """A timed call belongs to one group, so the counts must add back up."""
        groups = durations_by_operation(records)
        timed = [row for row in records if row.elapsed_ms is not None]

        assert sum(_count(group) for group in groups.values()) == len(timed), (
            "every timed call must be counted in exactly one group"
        )

    @given(records=TRACE_RUNS)
    @example(records=[])
    def test_each_group_totals_and_counts_its_own_calls(
        self, records: list[TraceRecord]
    ) -> None:
        """Each group totals its own calls, and never another's.

        Both figures are compared exactly. Every elapsed time is a whole number
        of milliseconds, so a total cannot drift; and the median of whole
        numbers is either one of them or their half-sum, which no rounding
        introduces.
        """
        groups = durations_by_operation(records)
        for operation in OPERATIONS:
            times = [
                row.elapsed_ms
                for row in records
                if _group_of(row.subcommand) == operation and row.elapsed_ms is not None
            ]
            if not times:
                assert groups[operation]["count"] == 0, (
                    f"{operation} must report no calls when it made none"
                )
                assert groups[operation]["total_ms"] is None, (
                    f"{operation} must report no total rather than a zero one"
                )
                continue
            assert groups[operation]["count"] == len(times), (
                f"{operation} must count the calls the wrapper timed"
            )
            assert groups[operation]["total_ms"] == sum(times), (
                f"{operation} must total its own calls and no others"
            )
            assert groups[operation]["median_ms"] == statistics.median(times), (
                f"{operation} must take the median of its own calls"
            )

    @given(run=_reordered_runs())
    def test_reordering_the_calls_does_not_change_the_reduction(
        self, run: tuple[list[TraceRecord], list[TraceRecord]]
    ) -> None:
        """Scenarios append to one trace, so their order must not decide a figure."""
        records, reordered = run

        assert durations_by_operation(reordered) == durations_by_operation(records), (
            "the reduction must not depend on the order calls were recorded in"
        )


class TestDurationValidation:
    """The reduction is a pure function over records, and stays one."""

    @pytest.mark.parametrize("operation", OPERATIONS)
    def test_a_group_reads_only_its_own_subcommand(self, operation: str) -> None:
        """Every operation, including `other`, is grouped by its own name."""
        groups = durations_by_operation([
            _record(operation, elapsed_ms=13),
        ])
        assert groups[operation]["count"] == 1, (
            f"a {operation} call must be timed under {operation}"
        )
        for name, group in groups.items():
            if name != operation:
                assert group["count"] == 0, (
                    f"a {operation} call must not be timed under {name}"
                )
