"""Unit tests for rendering the reduced summary as a readable table.

The table is what a reviewer reads to weigh the mount probes, so what is
pinned here is that the per-operation figures reach it, that a group with no
duration reads as `not reported` rather than as zero, and that an absent
breakdown is omitted rather than rendered as a misleading empty row.

The whole rendered table is pinned by snapshot for the two shapes a reviewer
meets: a run in which the mount fast path worked for one scenario, and a run
that fell back to `cp` throughout, which is the shape the investigation found
on the runner. A trace that was never enabled renders no table at all, so what
is pinned for it is the note the step summary receives instead.
"""

from __future__ import annotations

import dataclasses
import json
import typing as typ
from pathlib import Path

import pytest
from ci_resource_samples import Sample
from podman_operation_report import scenario_rows, table
from podman_operation_trace_summary import summarise, write_report
from podman_trace_records import TraceRecord

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion

TIMED_RECORD = TraceRecord(
    subcommand="mount",
    direction="none",
    scenario="ci-1-1-s01",
    status=0,
    elapsed_ms=5,
)


def _record(subcommand: str, **fields: object) -> TraceRecord:
    """Build a record directly, for the rendering tests."""
    return dataclasses.replace(TIMED_RECORD, subcommand=subcommand, **fields)


def _sample(monotonic: float) -> Sample:
    """Build one resource reading, of which only the clock matters here."""
    return Sample(
        monotonic=monotonic,
        busy_jiffies=0,
        total_jiffies=0,
        load_one_minute=0.0,
        memory_available_mebibytes=0.0,
        disk_free_gibibytes=0.0,
    )


# A run in which the fast path held for one scenario and failed for another:
# refused probes are followed by a copy in each direction, an exec, and a call
# the trace counts as `other`. Every figure the table renders is fixed here, so
# the snapshot cannot drift with the machine that runs it.
ENABLED_RUN = (
    _record("mount", status=125, elapsed_ms=84),
    _record("cp", direction="to_container", elapsed_ms=5100),
    _record("mount", status=125, elapsed_ms=96),
    _record("cp", direction="from_container", elapsed_ms=240),
    _record("exec", elapsed_ms=310),
    _record("mount", status=0, elapsed_ms=2, scenario="ci-1-1-s02"),
    _record("cp", direction="to_container", elapsed_ms=4300, scenario="ci-1-1-s02"),
    _record("unmount", elapsed_ms=41, scenario="ci-1-1-s02"),
)

# The shape the investigation found on the runner: every probe refused and
# every transfer served by `cp`, with no exec and no other call recorded.
FALLBACK_RUN = (
    _record("mount", status=125, elapsed_ms=120),
    _record("cp", direction="to_container", elapsed_ms=5200),
    _record("mount", status=125, elapsed_ms=118, scenario="ci-1-1-s02"),
    _record("cp", direction="to_container", elapsed_ms=4800, scenario="ci-1-1-s02"),
    _record("mount", status=125, elapsed_ms=133, scenario="ci-1-1-s03"),
    _record("cp", direction="to_container", elapsed_ms=6100, scenario="ci-1-1-s03"),
)

# The readings that bracket the runs above: two samples 240.5 seconds apart, so
# the rendered span is a fixed number rather than a measurement.
FIXED_SAMPLES = (_sample(100.0), _sample(340.5))


def _summary(
    records: tuple[TraceRecord, ...], *, armed: bool = True
) -> dict[str, object]:
    """Reduce *records* with the fixed resource window."""
    return summarise(records, FIXED_SAMPLES, armed=armed)


class TestOperationRows:
    """The per-operation block, which is what the decision reads."""

    def test_each_operation_appears_with_its_own_duration(self) -> None:
        """A reviewer must be able to weigh the probes against the copies."""
        rendered = table(
            summarise([
                _record("mount", status=125, elapsed_ms=84),
                _record("cp", direction="to_container", elapsed_ms=5000),
            ])
        )
        assert "| mount | 1 | 84 (84 median) |" in rendered, (
            "the refused probes' own duration must reach the table"
        )
        assert "| cp | 1 | 5000 (5000 median) |" in rendered, (
            "the copies' own duration must reach the table"
        )

    def test_an_absent_operation_reads_as_none_not_zero(self) -> None:
        """`no calls` and `no time reported` are different findings."""
        rendered = table(summarise([_record("mount", elapsed_ms=5)]))
        assert "| exec | none | not reported |" in rendered, (
            "an operation with no calls must read as none, not as zero"
        )

    def test_refused_probes_are_listed_apart_from_all_probes(self) -> None:
        """The recoverable cost must be readable without subtracting by hand."""
        rendered = table(
            summarise([
                _record("mount", status=125, elapsed_ms=84),
                _record("mount", status=0, elapsed_ms=1),
            ])
        )
        assert "| mount | 2 | 85 (42.5 median) |" in rendered, (
            "the mount row must still total every probe"
        )
        assert "| mount (refused) | 1 | 84 (84 median) |" in rendered, (
            "the refused probes must be listed on their own"
        )

    def test_no_refused_probe_omits_the_refused_row(self) -> None:
        """With nothing refused there is no recoverable cost to report."""
        rendered = table(summarise([_record("mount", status=0, elapsed_ms=1)]))
        assert "mount (refused)" not in rendered, (
            "an all-successful fast path must not report a refused row"
        )

    def test_an_older_summary_without_a_breakdown_still_renders(self) -> None:
        """A retained summary from before this breakdown must stay readable."""
        summary = summarise([_record("mount")])
        total = summary["total"]
        assert isinstance(total, dict), "the total must be a counts mapping"
        total.pop("by_operation")
        total.pop("failed_mount")
        rendered = table(summary)
        assert "mounts failed | 0" in rendered, (
            "the totals must render without the per-operation breakdown"
        )
        assert "| operation |" not in rendered, (
            "an absent breakdown must be omitted, not rendered empty"
        )

    def test_the_table_carries_the_counts_a_decision_names(self) -> None:
        """The task requires mount, cp, exec counts and the gate span."""
        rendered = table(
            summarise([
                _record("mount", status=125),
                _record("cp", direction="from_container"),
                _record("exec"),
            ])
        )
        for expected in (
            "mounts failed | 1",
            "mounts succeeded | 0",
            "copies out of containers | 1",
            "exec calls | 1",
            "resource samples | 0",
            "gate span s | None",
        ):
            assert expected in rendered, f"the table must carry {expected!r}"


class TestScenarioRows:
    """The per-scenario block, which attributes a probe to a transfer."""

    def test_each_scenario_gets_its_own_row(self) -> None:
        """Attribution needs the scenario's own counts, not the run's."""
        rendered = table(
            summarise([
                _record("mount", status=125, scenario="ci-1-1-s01"),
                _record("mount", scenario="ci-1-1-s02"),
                _record("cp", direction="to_container", scenario="ci-1-1-s02"),
            ])
        )
        assert "| ci-1-1-s01 | 1/0 | 0/0 | 0 |" in rendered, (
            "the failing scenario's own row must be rendered"
        )
        assert "| ci-1-1-s02 | 0/1 | 1/0 | 0 |" in rendered, (
            "the succeeding scenario's own row must be rendered"
        )

    def test_an_empty_trace_renders_no_scenario_block(self) -> None:
        """With nothing traced there are no scenarios to attribute."""
        rendered = table(summarise([]))
        assert "| scenario |" not in rendered, (
            "an empty trace must not render a scenario header"
        )

    def test_the_block_leads_with_a_blank_line(self) -> None:
        """The row list separates itself, because its caller joins without one.

        ``table()`` concatenates its blocks with a newline, so a block that did
        not lead with an empty element would butt its header against the last
        operation row and render as one broken table.
        """
        rows = scenario_rows({
            "ci-1-1-s01": {
                "mounts_failed": 1,
                "mounts_succeeded": 0,
                "copies_to_container": 0,
                "copies_from_container": 0,
                "executions": 0,
            }
        })
        assert not rows[0], "the scenario block must open with a blank line"
        assert rows[1].startswith("| scenario |"), (
            "the scenario block must head its own table"
        )

    def test_no_scenarios_renders_nothing_at_all(self) -> None:
        """An empty mapping must contribute no rows, not an empty table."""
        assert scenario_rows({}) == [], (
            "a run with no scenarios must contribute no rows"
        )


class TestSummaryShape:
    """The retained summary and the rendered table describe the same run."""

    @pytest.mark.parametrize("operation", ["mount", "cp", "exec", "other"])
    def test_the_breakdown_survives_the_summary_file(self, operation: str) -> None:
        """Every operation must round-trip through the JSON the run retains."""
        summary = summarise([_record(operation, elapsed_ms=9)])
        total = summary["total"]
        assert isinstance(total, dict), "the total must be a counts mapping"
        retained = json.loads(json.dumps(total))
        assert retained["by_operation"][operation]["total_ms"] == 9, (
            f"the {operation} duration must survive the summary file"
        )


class TestRenderedLayout:
    """The whole table as it reaches the step summary a reviewer reads.

    The tests above probe a row or a total each. Rendering is the contract this
    class pins: whether the operation and scenario blocks are present, what they
    follow, how the columns fall, and which counts are titled what. A run that
    renders the right figures under the wrong headings, or drops a block
    between the totals and the scenarios, reads as a different finding, and no
    probe for a single fragment catches that. Only the whole rendered table,
    compared against a reviewed snapshot, does.
    """

    def test_the_snapshot_records_a_mixed_run(
        self, snapshot: SnapshotAssertion
    ) -> None:
        """A run that mounted for one scenario and fell back for another.

        Parameters
        ----------
        snapshot : SnapshotAssertion
            Syrupy fixture holding the reviewed rendering, supplied by the
            module's constants rather than by the host.
        """
        summary = _summary(ENABLED_RUN)
        total = summary["total"]
        assert isinstance(total, dict), "the total must be a counts mapping"
        assert (total["mounts_failed"], total["mounts_succeeded"]) == (2, 1), (
            "the mixed run must carry both a refused probe and a successful one"
        )
        assert summary["scenarios"], "a mixed run must attribute calls to scenarios"
        assert table(summary) == snapshot, "the rendered table must match the snapshot"

    def test_the_snapshot_records_the_copy_fallback(
        self, snapshot: SnapshotAssertion
    ) -> None:
        """The runner's own shape: every probe refused, every copy through `cp`.

        Parameters
        ----------
        snapshot : SnapshotAssertion
            Syrupy fixture holding the reviewed rendering, supplied by the
            module's constants rather than by the host.
        """
        summary = _summary(FALLBACK_RUN)
        total = summary["total"]
        assert isinstance(total, dict), "the total must be a counts mapping"
        assert total["mounts_succeeded"] == 0, (
            "the fallback run must have shown no working mount"
        )
        assert total["executions"] == 0, "the fallback run must have run no exec"
        assert total["copies_to_container"] == total["mounts_failed"], (
            "each refused probe must have been followed by a copy into the container"
        )
        assert table(summary) == snapshot, "the rendered table must match the snapshot"

    def test_a_disabled_trace_renders_no_table(
        self, tmp_path: Path, snapshot: SnapshotAssertion
    ) -> None:
        """`table` describes a run, and this unarmed run recorded no operations.

        `write_report` is what an unarmed trace meets, since the writer is the
        one place that knows whether the trace was ever enabled; it writes the
        note instead. The snapshot pins that note where it lands, and the text
        `table` would have produced is asserted absent from it, so a writer
        that started emitting an empty table would show up.

        Parameters
        ----------
        tmp_path : Path
            Pytest's temporary directory, holding the step summary.
        snapshot : SnapshotAssertion
            Syrupy fixture holding the reviewed rendering, supplied by the
            module's constants rather than by the host.
        """
        summary = _summary((), armed=False)
        assert summary["trace_disabled"], "an empty trace must read as disabled"
        assert not summary["trace_armed"], (
            "the fixture must be a trace that was never enabled"
        )
        total = summary["total"]
        assert isinstance(total, dict), "the total must be a counts mapping"
        assert total["mounts_failed"] == 0, (
            "a disabled run must report no mount calls rather than an absent field"
        )
        destination = tmp_path / "step-summary.md"
        write_report(summary, str(destination))
        rendered = destination.read_text(encoding="utf-8")
        assert table(summary) not in rendered, (
            "an unarmed trace must not put the table into the step summary"
        )
        assert rendered == snapshot, "the step summary must match the snapshot"
