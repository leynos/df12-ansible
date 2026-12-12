"""Unit tests for the Podman operation-trace reduction.

Reading the wrapper's lines is pinned in ``test_podman_trace_records.py``; what
is pinned here is the arithmetic and the two summaries built from it. A
miscounted direction would swap a put for a fetch, and a null timing read as
zero would draw every duration towards an instant, so both are asserted
directly rather than through the table they render.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
from ci_resource_samples import Sample
from podman_operation_report import as_json
from podman_operation_trace_summary import (
    REPORT_NAME,
    SUMMARY_NAME,
    OperationCounts,
    TraceError,
    TraceRecord,
    report,
    summarise,
)

# A successful call in the first scenario. Each test changes only the fields
# it is about, so the rest stay at values that cannot be mistaken for the
# finding.
NEUTRAL_RECORD = TraceRecord(
    subcommand="mount",
    direction="none",
    scenario="ci-1-1-s01",
    status=0,
    elapsed_ms=5,
)


def _record(subcommand: str, **fields: object) -> TraceRecord:
    """Build a record directly, for the reduction tests."""
    return dataclasses.replace(NEUTRAL_RECORD, subcommand=subcommand, **fields)


def _line(subcommand: str, **fields: object) -> str:
    """Render one trace line as the wrapper writes it."""
    base: dict[str, object] = {
        "subcommand": subcommand,
        "direction": "none",
        "scenario": "ci-1-1-s01",
        "status": 0,
        "elapsed_ms": 5,
    }
    return json.dumps({**base, **fields})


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


class TestReduction:
    """The counts and timings a decision reads."""

    def test_mounts_are_split_by_outcome(self) -> None:
        """Failed probes are the cost under investigation; successes forbid it."""
        counts = summarise([
            _record("mount", status=125),
            _record("mount", status=125),
            _record("mount"),
        ])["total"]
        assert isinstance(counts, dict), "the scenario total must be a counts mapping"
        assert (counts["mounts_failed"], counts["mounts_succeeded"]) == (2, 1), (
            "mounts must be split by outcome"
        )

    def test_copies_are_split_by_direction(self) -> None:
        """A reversed direction would swap a put for a fetch."""
        counts = summarise([
            _record("cp", direction="to_container"),
            _record("cp", direction="from_container"),
            _record("cp", direction="from_container"),
        ])["total"]
        assert isinstance(counts, dict), "the scenario total must be a counts mapping"
        assert (counts["copies_to_container"], counts["copies_from_container"]) == (
            1,
            2,
        ), "copies must be split by direction"

    def test_unnamed_subcommands_fall_under_other(self) -> None:
        """`unmount` and the bare-name probes are counted, not lost."""
        counts = summarise([
            _record("unmount"),
            _record("other"),
            _record("exec"),
        ])["total"]
        assert isinstance(counts, dict), "the scenario total must be a counts mapping"
        assert (counts["other"], counts["executions"]) == (2, 1), (
            "unmount must count as other, not vanish"
        )

    def test_durations_ignore_unknown_timings(self) -> None:
        """A null timing neither counts as zero nor draws the sum to it."""
        counts = summarise([
            _record("mount", elapsed_ms=10),
            _record("mount", elapsed_ms=None),
            _record("mount", elapsed_ms=20),
        ])["total"]
        assert isinstance(counts, dict), "the scenario total must be a counts mapping"
        assert (counts["total_duration_ms"], counts["median_duration_ms"]) == (
            30,
            15.0,
        ), "unknown timings must be excluded from both duration figures"

    def test_no_recorded_timing_reports_unknown(self) -> None:
        """With nothing timed, the report says unknown rather than zero."""
        counts = summarise([_record("mount", elapsed_ms=None)])["total"]
        assert isinstance(counts, dict), "the scenario total must be a counts mapping"
        assert counts["total_duration_ms"] is None, (
            "with nothing timed the total must be unknown"
        )
        assert counts["median_duration_ms"] is None, (
            "with nothing timed the median must be unknown"
        )

    def test_scenarios_are_reduced_separately(self) -> None:
        """The per-scenario breakdown is what attributes a probe to a transfer."""
        summary = summarise([
            _record("mount", scenario="ci-1-1-s01", status=125),
            _record("mount", scenario="ci-1-1-s01", status=125),
            _record("mount", scenario="ci-1-1-s02"),
        ])
        scenarios = summary["scenarios"]
        assert isinstance(scenarios, dict), (
            "the per-scenario breakdown must be a mapping"
        )
        assert scenarios["ci-1-1-s01"]["mounts_failed"] == 2, (
            "each scenario's failures must be counted separately"
        )
        assert scenarios["ci-1-1-s02"]["mounts_succeeded"] == 1, (
            "each scenario's successes must be counted separately"
        )

    def test_empty_trace_reports_disabled_not_zero(self) -> None:
        """`not measured` must not read as `measured nothing`."""
        summary = summarise([])
        assert summary["trace_disabled"] is True, (
            "an empty trace must read as disabled, not as zero operations"
        )
        total = summary["total"]
        assert isinstance(total, dict), "the total must be a counts mapping"
        assert total["mounts_failed"] == 0, (
            "a disabled trace must report no failures, not an absent field"
        )

    def test_resource_window_brackets_the_run(self) -> None:
        """The sampler's first and last readings bound the gate's span."""
        summary = summarise([_record("mount")], [_sample(100.0), _sample(340.5)])
        assert (summary["resource_samples"], summary["gate_span_seconds"]) == (
            2,
            240.5,
        ), "the first and last readings must bound the gate's span"

    def test_missing_samples_report_an_absent_window(self) -> None:
        """Without readings there is no span, and the counts still stand."""
        summary = summarise([_record("mount")])
        assert summary["resource_samples"] == 0, (
            "with no readings the count must be zero"
        )
        assert summary["gate_span_seconds"] is None, "with no readings there is no span"

    def test_counts_render_as_a_mapping(self) -> None:
        """The summary file's shape is the as_json mapping, not a repr."""
        counts = OperationCounts(
            mounts_failed=1,
            mounts_succeeded=0,
            copies_to_container=0,
            copies_from_container=0,
            executions=0,
            other=0,
            total_duration_ms=5,
            median_duration_ms=5.0,
        )
        assert as_json(counts)["mounts_failed"] == 1, (
            "the summary must render counts as a mapping"
        )


class TestReport:
    """Writing the summaries into the run's log directory."""

    def test_report_writes_both_summaries(self, tmp_path: Path) -> None:
        """The retained JSON and the readable table are both written."""
        trace = tmp_path / "trace.jsonl"
        trace.write_text(_line("mount", status=125) + "\n", encoding="utf-8")
        summary = report(trace, tmp_path / "absent.jsonl", tmp_path)
        assert json.loads((tmp_path / SUMMARY_NAME).read_text(encoding="utf-8")) == (
            json.loads(json.dumps(summary))
        ), "the retained summary must round-trip the reduction"
        assert "mounts failed | 1" in (tmp_path / REPORT_NAME).read_text(
            encoding="utf-8"
        ), "the readable table must carry the failure count"

    def test_missing_trace_reports_disabled(self, tmp_path: Path) -> None:
        """A run without the trace flag still writes a summary, saying so."""
        summary = report(
            tmp_path / "absent.jsonl", tmp_path / "absent-samples.jsonl", tmp_path
        )
        assert summary["trace_disabled"] is True, (
            "a missing trace must be reported as disabled"
        )

    def test_directory_is_created_when_absent(self, tmp_path: Path) -> None:
        """The summary step creates the log directory if nothing else did."""
        summary = report(
            tmp_path / "absent.jsonl",
            tmp_path / "absent-samples.jsonl",
            tmp_path / "new",
        )
        assert (tmp_path / "new" / SUMMARY_NAME).exists(), (
            "the summary step must create its directory"
        )
        assert summary["trace_disabled"] is True, (
            "a missing trace must still be reported as disabled"
        )

    def test_malformed_trace_propagates(self, tmp_path: Path) -> None:
        """A trace that exists but is not a trace is a failure."""
        trace = tmp_path / "trace.jsonl"
        trace.write_text("nonsense\n", encoding="utf-8")
        with pytest.raises(TraceError):
            report(trace, tmp_path / "absent.jsonl", tmp_path)
