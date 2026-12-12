"""Tests for the CI resource sampler and its readings.

The sampler exists to answer a sizing question, so the failure that matters is
the quiet one: a summary that reports an idle run because it collected nothing.
These tests drive the readings against a controlled ``/proc``, exercise the
reduction over known samples, and run the real lifecycle against a real child
process so that the start, stop and report path is proven rather than
described.
"""

from __future__ import annotations

import dataclasses
import json
import os
import signal
import time
import typing as typ

import pytest
from ci_resource_sampler import main
from ci_resource_samples import (
    Sample,
    SamplerError,
    load_samples,
    read_sample,
    summarise,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

STAT_LINE = "cpu  100 0 100 700 100 0 0 0 0 0\n"
MEMINFO = "MemTotal:       8000000 kB\nMemAvailable:   4096000 kB\n"
LOADAVG = "1.50 1.20 1.00 2/300 1234\n"


def _write_proc(root: Path, stat: str = STAT_LINE) -> Path:
    """Write a controlled ``/proc`` tree and return its root."""
    (root / "stat").write_text(stat, encoding="utf-8")
    (root / "meminfo").write_text(MEMINFO, encoding="utf-8")
    (root / "loadavg").write_text(LOADAVG, encoding="utf-8")
    return root


NEUTRAL_SAMPLE = Sample(
    monotonic=0.0,
    busy_jiffies=0,
    total_jiffies=0,
    load_one_minute=1.0,
    memory_available_mebibytes=4000.0,
    disk_free_gibibytes=10.0,
)


def _counters(monotonic: float, busy: int, total: int) -> Sample:
    """Build one sample varying only the processor counters."""
    return dataclasses.replace(
        NEUTRAL_SAMPLE, monotonic=monotonic, busy_jiffies=busy, total_jiffies=total
    )


def _sample(**changes: float) -> Sample:
    """Build one sample by changing fields of a neutral reading.

    Each reduction test varies only the fields it is about, so the rest stay
    at values that cannot be mistaken for the finding.
    """
    return dataclasses.replace(NEUTRAL_SAMPLE, **changes)


class TestReadings:
    """Taking one reading from a controlled ``/proc``."""

    def test_idle_and_iowait_are_both_counted_as_idle(self, tmp_path: Path) -> None:
        """Waiting on input or output is the state this measurement hunts.

        A share that counted iowait as busy would report a wait-heavy lane as
        saturated, which is the opposite of the finding.
        """
        sample = read_sample(_write_proc(tmp_path), tmp_path)
        assert sample.total_jiffies == 1000, "every field must be totalled"
        assert sample.busy_jiffies == 200, "idle and iowait must not count as busy"

    def test_load_and_memory_are_read(self, tmp_path: Path) -> None:
        """The one-minute load and MemAvailable come from their own files."""
        sample = read_sample(_write_proc(tmp_path), tmp_path)
        assert sample.load_one_minute == pytest.approx(1.5), (
            "load must be the first field"
        )
        assert sample.memory_available_mebibytes == pytest.approx(4000.0), (
            "MemAvailable must be converted from kibibytes"
        )

    def test_free_disk_is_reported_for_the_named_mount(self, tmp_path: Path) -> None:
        """Free space is read from the filesystem, not shelled out for."""
        sample = read_sample(_write_proc(tmp_path), tmp_path)
        assert sample.disk_free_gibibytes > 0, "a real mount reports free space"

    def test_a_missing_aggregate_line_is_refused(self, tmp_path: Path) -> None:
        """A ``/proc/stat`` without its aggregate line cannot be summarised."""
        _write_proc(tmp_path, stat="intr 1 2 3\n")
        with pytest.raises(SamplerError, match="aggregate cpu line"):
            read_sample(tmp_path, tmp_path)

    def test_a_missing_memavailable_is_refused(self, tmp_path: Path) -> None:
        """A kernel too old to report MemAvailable is a collection failure."""
        _write_proc(tmp_path)
        (tmp_path / "meminfo").write_text("MemTotal: 1 kB\n", encoding="utf-8")
        with pytest.raises(SamplerError, match="MemAvailable"):
            read_sample(tmp_path, tmp_path)

    def test_a_sample_round_trips_through_json(self, tmp_path: Path) -> None:
        """The file written is the file read back."""
        original = read_sample(_write_proc(tmp_path), tmp_path)
        assert Sample(**json.loads(original.as_json())) == original, (
            "a sample must survive its own serialisation"
        )


class TestReduction:
    """Reducing a run's samples to the sizing figures."""

    def test_the_busy_share_is_taken_between_neighbours(self) -> None:
        """A share is meaningful only between two cumulative readings."""
        summary = summarise([
            _counters(0.0, 0, 0),
            _counters(10.0, 50, 100),
            _counters(20.0, 150, 200),
        ])
        assert summary.mean_busy_share == pytest.approx(0.75), (
            "the mean must average the pairwise shares"
        )
        assert summary.peak_busy_share == pytest.approx(1.0), (
            "the peak must be the highest pairwise share"
        )

    def test_the_worst_of_each_resource_is_reported(self) -> None:
        """A sizing decision reads the peak load and the lowest headroom."""
        summary = summarise([
            _sample(memory_available_mebibytes=6000.0, disk_free_gibibytes=12.0),
            _sample(
                monotonic=10.0,
                busy_jiffies=10,
                total_jiffies=100,
                load_one_minute=7.5,
                memory_available_mebibytes=2100.0,
                disk_free_gibibytes=9.5,
            ),
        ])
        assert summary.peak_load_one_minute == pytest.approx(7.5), "peak load"
        assert summary.minimum_memory_available_mebibytes == pytest.approx(2100.0), (
            "minimum MemAvailable"
        )
        assert summary.minimum_disk_free_gibibytes == pytest.approx(9.5), (
            "minimum free disk"
        )
        assert summary.duration_seconds == pytest.approx(10.0), "window duration"

    def test_one_sample_is_a_collection_failure(self) -> None:
        """Too few samples must name the failure, never report an idle run."""
        with pytest.raises(SamplerError, match="at least two samples"):
            summarise([_sample()])

    def test_stalled_counters_are_a_collection_failure(self) -> None:
        """Counters that never advanced describe no window at all."""
        with pytest.raises(SamplerError, match="advanced the processor counters"):
            summarise([_counters(0.0, 0, 100), _counters(10.0, 0, 100)])

    def test_the_report_names_every_figure(self) -> None:
        """Every figure a decision needs appears in the rendered report."""
        report = summarise([_counters(0.0, 0, 0), _counters(10.0, 50, 100)]).as_text()
        for heading in (
            "mean cpu busy share",
            "peak cpu busy share",
            "peak load 1m",
            "min MemAvailable MiB",
            "min disk free GiB",
        ):
            assert heading in report, f"the report must state {heading}"


class TestSampleFiles:
    """Reading back a run's recorded samples."""

    def test_a_missing_file_is_refused(self, tmp_path: Path) -> None:
        """An absent file means the sampler never ran, which is a failure."""
        with pytest.raises(SamplerError, match="no sample file"):
            load_samples(tmp_path / "absent.jsonl")

    def test_a_malformed_line_names_its_position(self, tmp_path: Path) -> None:
        """A partial file must say which line defeated it."""
        path = tmp_path / "samples.jsonl"
        path.write_text('{"monotonic": 0.0}\n', encoding="utf-8")
        with pytest.raises(SamplerError, match=r"samples.jsonl:1"):
            load_samples(path)

    def test_blank_lines_are_tolerated(self, tmp_path: Path) -> None:
        """A trailing newline is not a malformed sample."""
        path = tmp_path / "samples.jsonl"
        path.write_text(_sample().as_json() + "\n\n", encoding="utf-8")
        assert len(load_samples(path)) == 1, "a blank line must be skipped"


class TestLifecycle:
    """The start, sample and stop path, against a real child process."""

    def test_start_records_a_live_process_and_stop_reports(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The whole lifecycle runs, and the stop step prints the figures.

        The sampler is a background process that must survive the step that
        started it, so this exercises a real child rather than a fake: a test
        that described the lifecycle would not have shown whether it detaches.
        """
        samples = tmp_path / "samples.jsonl"
        pid_file = tmp_path / "sampler.pid"
        summary = tmp_path / "summary.md"
        status = main([
            "start",
            "--samples",
            str(samples),
            "--pid-file",
            str(pid_file),
            "--interval",
            "0.1",
        ])
        assert status == 0, "start must succeed"
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if len(samples.read_text(encoding="utf-8").splitlines()) >= 2:
                break
            time.sleep(0.1)
        status = main([
            "stop",
            "--samples",
            str(samples),
            "--pid-file",
            str(pid_file),
            "--summary",
            str(summary),
        ])
        assert status == 0, "stop must succeed"
        assert "mean cpu busy share" in capsys.readouterr().out, (
            "stop must print the report"
        )
        assert "Runner resources" in summary.read_text(encoding="utf-8"), (
            "stop must append the report to the named summary"
        )
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)

    def test_stop_without_a_recorded_process_fails(self, tmp_path: Path) -> None:
        """A missing process id is a collection failure, reported as one."""
        assert (
            main([
                "stop",
                "--samples",
                str(tmp_path / "samples.jsonl"),
                "--pid-file",
                str(tmp_path / "absent.pid"),
            ])
            == 1
        ), "stop must fail when the sampler was never started"

    def test_a_bounded_run_writes_the_requested_samples(self, tmp_path: Path) -> None:
        """The loop honours a bounded iteration count, as the tests need."""
        samples = tmp_path / "samples.jsonl"
        status = main([
            "run",
            "--samples",
            str(samples),
            "--interval",
            "0.01",
            "--iterations",
            "3",
        ])
        assert status == 0, "a bounded run must succeed"
        assert len(load_samples(samples)) == 3, "each iteration writes one sample"

    def test_the_loop_stops_on_a_termination_signal(self, tmp_path: Path) -> None:
        """A signalled sampler writes its final line and exits.

        Sending the signal to this process would end the test run, so the
        handler is exercised through the child the lifecycle actually spawns.
        """
        samples = tmp_path / "samples.jsonl"
        pid_file = tmp_path / "sampler.pid"
        main([
            "start",
            "--samples",
            str(samples),
            "--pid-file",
            str(pid_file),
            "--interval",
            "0.05",
        ])
        pid = int(pid_file.read_text(encoding="utf-8").strip())
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not samples.read_text(encoding="utf-8"):
            time.sleep(0.05)
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            exited, _status = os.waitpid(pid, os.WNOHANG)
            if exited:
                break
            time.sleep(0.05)
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_a_blank_environment_value_does_not_satisfy_a_required_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A variable set to the empty string is unset, not a path named ``''``."""
    monkeypatch.setenv("CI_SAMPLER_SAMPLES", "   ")
    monkeypatch.setenv("CI_SAMPLER_PID_FILE", str(tmp_path / "sampler.pid"))
    assert main(["stop"]) == 1, "a blank value must be refused, not used"
