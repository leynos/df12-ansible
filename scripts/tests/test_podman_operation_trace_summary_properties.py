"""What the operation-trace reduction must hold for every run.

The per-scenario breakdown is what attributes a probe to a transfer, so a run's
figures have to survive being cut into scenarios and added back up. The named
examples in :mod:`test_podman_operation_trace_summary` pin a handful of runs;
these hold over generated ones, because the failure that matters is the one a
reader meets on a run whose shape nobody wrote a case for.

The records are built here rather than shared with the example tests. What a
generated run has to satisfy (the wrapper's own vocabulary of operations) is
the subject of these properties, and a shared builder would let the examples
quietly change what "a run" means for both modules at once.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from hypothesis import given, settings
from hypothesis import strategies as st
from podman_operation_trace_summary import OperationCounts, TraceRecord, summarise
from podman_trace_records import SUBCOMMANDS

# Every scalar count the summary reports, read from the dataclass so a field
# added to it cannot quietly fall out of the sum.
_COUNTED_FIELDS = tuple(
    field.name for field in dataclasses.fields(OperationCounts) if field.type == "int"
)
# A time the wrapper could not read is one of its real outcomes, so it is
# generated beside the readable ones rather than assumed away.
_SCENARIOS = st.sampled_from(["ci-1-1-s01", "ci-1-1-s02", "ci-2-1-s03"])
_COPY_DIRECTIONS = st.sampled_from(["to_container", "from_container"])
_ELAPSED = st.one_of(st.none(), st.integers(min_value=0, max_value=10**6))


@st.composite
def _runs(draw: st.DrawFn) -> list[TraceRecord]:
    """Build a run of the records the wrapper could have written.

    The direction is drawn with the subcommand rather than beside it, because
    a copy is the only operation that carries one. A generator free to pair
    them could offer a copy with no direction, which no run can write and no
    count covers, and the properties below would then fail on their own input
    rather than on the reduction they are about.
    """
    rows: list[TraceRecord] = []
    for _ in range(draw(st.integers(min_value=0, max_value=12))):
        subcommand = draw(st.sampled_from(SUBCOMMANDS))
        rows.append(
            TraceRecord(
                subcommand=subcommand,
                direction=draw(_COPY_DIRECTIONS) if subcommand == "cp" else "none",
                scenario=draw(_SCENARIOS),
                status=draw(st.sampled_from([0, 125])),
                elapsed_ms=draw(_ELAPSED),
            )
        )
    return rows


def _counted(groups: dict[str, dict[str, object]]) -> int:
    """Return the operations the run's scenario groups account for.

    The count fields are ints by :class:`OperationCounts`' declaration, but the
    summary is read back as ``object`` mappings, so the narrowing is the cast the
    reduction's own callers use rather than a check this test would be asserting
    about the reduction.
    """
    return sum(
        typ.cast("int", group[field])
        for group in groups.values()
        for field in _COUNTED_FIELDS
    )


class TestReductionProperties:
    """What the reduction must hold for every run, not just the pinned ones."""

    @given(records=_runs())
    @settings(max_examples=100)
    def test_the_total_is_the_sum_of_the_scenario_groups(
        self, records: list[TraceRecord]
    ) -> None:
        """Cutting a run into scenarios must not lose or invent an operation."""
        summary = summarise(records)
        total = typ.cast("dict[str, object]", summary["total"])
        groups = typ.cast("dict[str, dict[str, object]]", summary["scenarios"])
        for field in _COUNTED_FIELDS:
            summed = sum(typ.cast("int", group[field]) for group in groups.values())
            assert total[field] == summed, (
                f"{field} totals {total[field]} across the run but {summed} "
                f"across its {len(groups)} scenario(s)"
            )

    @given(records=_runs())
    @settings(max_examples=100)
    def test_every_record_lands_in_exactly_one_group(
        self, records: list[TraceRecord]
    ) -> None:
        """A record counted twice doubles a scenario's cost; not at all, hides it."""
        groups = typ.cast(
            "dict[str, dict[str, object]]", summarise(records)["scenarios"]
        )
        counted = _counted(groups)
        assert counted == len(records), (
            f"{len(records)} record(s) were counted as {counted}"
        )
        carried = {row.scenario for row in records}
        for scenario in groups:
            assert scenario in carried, (
                f"{scenario} was grouped though the run never carried it"
            )

    @given(records=_runs())
    @settings(max_examples=50)
    def test_reversing_the_records_does_not_move_the_total(
        self, records: list[TraceRecord]
    ) -> None:
        """The file's order is several scenarios interleaving, not a pipeline."""
        assert summarise(list(reversed(records))) == summarise(records), (
            "reversing the trace must not move the run's figures"
        )
