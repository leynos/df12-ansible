"""Tests for the summary command's own boundary: exit status and stderr.

The arithmetic is pinned in :mod:`test_podman_operation_trace_summary` and the
properties in
:mod:`test_podman_operation_trace_summary_properties`. What is pinned here is
how the command behaves at the edges a lane actually meets: a trace nobody
armed, one that was armed and recorded nothing, a trace that cannot be read,
and readings that could not be read. Those are the cases where a wrong exit
status either fails a healthy run or hides a broken measurement, so each is
asserted through ``main()`` and against the streams a job log carries rather
than through the reduction underneath it.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

from podman_operation_trace_summary import SUMMARY_NAME, main

if typ.TYPE_CHECKING:
    # Only the fixture annotations name pytest; the fixtures themselves are
    # injected by name, so the module is not needed at run time.
    import pytest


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


class TestLifecycle:
    """The command-line boundary, including the disabled path."""

    def _nothing_to_trace(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Point the command at a log directory with nothing in it."""
        monkeypatch.setenv("MOLECULE_LOG_DIRECTORY", str(tmp_path))
        monkeypatch.setenv("PODMAN_TRACE_FILE", str(tmp_path / "absent.jsonl"))
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    def test_disabled_trace_reports_and_succeeds(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A job with no trace file exits 0 and says the trace is disabled."""
        monkeypatch.delenv("MOLECULE_LOG_DIRECTORY", raising=False)
        monkeypatch.delenv("PODMAN_TRACE_FILE", raising=False)

        assert main([]) == 0, "a job with no trace must not fail"
        assert "trace disabled" in capsys.readouterr().out, (
            "the disabled state must be stated, not left silent"
        )

    def test_step_summary_receives_the_table(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The workflow's step summary is where a reviewer reads the counts."""
        trace = tmp_path / "trace.jsonl"
        trace.write_text(_line("mount", status=125) + "\n", encoding="utf-8")
        summary_path = tmp_path / "step-summary.md"
        monkeypatch.setenv("MOLECULE_LOG_DIRECTORY", str(tmp_path))
        monkeypatch.setenv("PODMAN_TRACE_FILE", str(trace))
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))

        assert main([]) == 0, "the step must succeed when a trace is present"
        rendered = summary_path.read_text(encoding="utf-8")
        assert "### Podman operations" in rendered, (
            "the step summary must carry the operations heading"
        )
        assert "mounts failed | 1" in rendered, (
            "the step summary must carry the failure count"
        )

    def test_step_summary_says_disabled_when_nothing_was_traced(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A disabled trace is reported in the summary, not left blank."""
        summary_path = tmp_path / "step-summary.md"
        self._nothing_to_trace(tmp_path, monkeypatch)
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_path))

        assert main([]) == 0, "a job with no trace must not fail"
        assert "trace disabled" in summary_path.read_text(encoding="utf-8"), (
            "the step summary must say the trace is disabled"
        )

    def test_malformed_trace_fails_the_step(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A malformed trace is a failure: the measurement is not what it claims."""
        trace = tmp_path / "trace.jsonl"
        trace.write_text("nonsense\n", encoding="utf-8")
        monkeypatch.setenv("MOLECULE_LOG_DIRECTORY", str(tmp_path))
        monkeypatch.setenv("PODMAN_TRACE_FILE", str(trace))
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

        assert main([]) == 1, "a malformed trace must fail the step"
        assert "podman operations:" in capsys.readouterr().err, (
            "the failure must be reported on stderr"
        )

    def test_an_armed_trace_that_recorded_nothing_fails(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The job declares the trace enabled, so an empty trace is its own failure."""
        self._nothing_to_trace(tmp_path, monkeypatch)

        assert main(["--trace-armed"]) == 1, (
            "a trace the job armed and that recorded nothing must fail the step"
        )
        assert "armed but recorded nothing" in capsys.readouterr().err, (
            "the empty armed trace must be named, not reported as disabled"
        )

    def test_the_job_variable_arms_the_trace(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The workflow declares the flag, so the step needs no argument."""
        self._nothing_to_trace(tmp_path, monkeypatch)
        monkeypatch.setenv("PODMAN_TRACE_ENABLED", "true")
        assert main([]) == 1, "the job's own declaration must arm the trace"
        monkeypatch.setenv("PODMAN_TRACE_ENABLED", "false")
        assert main([]) == 0, (
            "only an exact 'true' may arm the trace, so the job's 'false' does not"
        )

    def test_an_unarmed_empty_trace_is_still_disabled_and_succeeds(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A run without the flag is legitimate, and must not be made a failure."""
        self._nothing_to_trace(tmp_path, monkeypatch)

        assert main(["--no-trace-armed"]) == 0, (
            "a trace nobody armed must not fail the step"
        )
        captured = capsys.readouterr()
        assert "trace disabled" in captured.out, "the disabled state must be stated"
        assert not captured.err, "an unarmed run has nothing to warn about"

    def test_unreadable_samples_warn_without_failing(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Lost readings are named, but the run's own counts are still published."""
        trace = tmp_path / "trace.jsonl"
        trace.write_text(_line("mount", status=125) + "\n", encoding="utf-8")
        samples = tmp_path / "samples.jsonl"
        samples.write_text("{not a sample\n", encoding="utf-8")
        self._nothing_to_trace(tmp_path, monkeypatch)
        monkeypatch.setenv("PODMAN_TRACE_FILE", str(trace))

        assert main(["--samples", str(samples)]) == 0, (
            "readings that could not be read must not fail the run"
        )
        assert "samples malformed" in capsys.readouterr().err, (
            "the lost readings must be named rather than read as an empty window"
        )
        written = json.loads((tmp_path / SUMMARY_NAME).read_text(encoding="utf-8"))
        assert written["samples_error"] == "malformed", (
            "the summary must record why the readings are missing"
        )
        assert written["total"]["mounts_failed"] == 1, (
            "the operation counts must survive lost readings"
        )

    def test_samples_that_cannot_be_opened_warn_without_failing(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A file that exists but will not open must not abort the summary.

        A malformed reading and an unopenable one are the same failure from the
        summary's side: neither yields readings, and neither may withhold the
        operation counts, which are the measurement the readings only
        contextualize. The file is made to raise on read rather than given a
        mode, so the test holds on a run as root too, where a `0o000` file is
        still readable and would leave this path untested.
        """
        trace = tmp_path / "trace.jsonl"
        trace.write_text(_line("mount", status=125) + "\n", encoding="utf-8")
        samples = tmp_path / "samples.jsonl"
        samples.write_text("{}\n", encoding="utf-8")
        self._nothing_to_trace(tmp_path, monkeypatch)
        monkeypatch.setenv("PODMAN_TRACE_FILE", str(trace))

        real_read_text = Path.read_text

        def _refuse_the_samples(
            path: Path,
            encoding: str | None = None,
            errors: str | None = None,
        ) -> str:
            """Read normally, except for the samples file this test targets.

            The signature mirrors the Python 3.12 ``read_text`` stub, which is
            what the typecheck gate resolves. Adding the ``newline`` parameter
            that 3.13 introduced would type-check only against a newer
            interpreter's stub and fail the gate. ``load_samples`` reads with
            ``read_text(encoding="utf-8")``, so keyword forwarding covers the
            only call this stands in for.
            """
            if path == samples:
                raise PermissionError(13, "Permission denied", str(path))
            return real_read_text(path, encoding=encoding, errors=errors)

        monkeypatch.setattr(Path, "read_text", _refuse_the_samples)

        assert main(["--samples", str(samples)]) == 0, (
            "readings that could not be opened must not fail the run"
        )
        assert "samples unreadable" in capsys.readouterr().err, (
            "an unopenable reading must be named rather than read as empty"
        )
        written = json.loads((tmp_path / SUMMARY_NAME).read_text(encoding="utf-8"))
        assert written["samples_error"] == "unreadable", (
            "the summary must distinguish an unopenable file from a malformed one"
        )
        assert written["total"]["mounts_failed"] == 1, (
            "the operation counts must survive a reading that cannot be opened"
        )
