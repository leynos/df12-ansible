"""What the reporting step publishes, and what it must never do instead.

The reporting step runs on ``if: always()`` after a gate that may have just
failed, so its exit status must stay the gate's own and its output must
describe the evidence that exists. Each case below sets up one way that could
go wrong -- a summary that replaced the sampler's, an evidence file that
disagreed with the printed table, an absurd input that raised -- and asserts
the step survives it.

Nothing here reads the developer's own log directory or touches a service: the
evidence is built in a temporary directory, and the only state written is
inside it.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
from ci_evidence_reads import TelemetryStatus
from ci_molecule_profile import (
    EVIDENCE_FILE_NAME,
    GateEvidence,
    collect_gate_evidence,
    main,
    write_evidence,
)
from ci_molecule_profile_fixtures import (
    PACKAGES,
    SYSTEM,
    log_directory,
    run_telemetry_line,
    telemetry_line,
)
from molecule_profile_cases import FAILURE_CASE, INCOMPLETE_CASE, SUCCESS_CASE, recorded
from molecule_profile_records import ActionRecord, ScenarioProfile, TaskRecord
from molecule_profile_serialization import profile_reading

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


def test_the_evidence_document_carries_what_the_report_rendered(tmp_path: Path) -> None:
    """The retained JSON must describe the same run the summary printed.

    The summary is for a human reading a run page; the JSON is what a later
    comparison reads. If they disagreed, the durable evidence would describe a
    different run from the one that was published.
    """
    directory = log_directory(
        tmp_path,
        telemetry=[
            telemetry_line(PACKAGES, elapsed_ms=214_500),
            run_telemetry_line(305_700),
        ],
    )
    evidence = collect_gate_evidence(directory)
    diagnostic = write_evidence(directory, evidence)
    document = json.loads((directory / EVIDENCE_FILE_NAME).read_text())

    assert diagnostic is None, "writing the evidence must succeed here"
    assert document["run_seconds"] == pytest.approx(305.7), (
        "the evidence must carry the run duration the report printed"
    )
    scenarios = document["scenarios"]
    assert [scenario["target"] for scenario in scenarios] == [PACKAGES], (
        "the evidence must name each scenario by its scheduled target"
    )
    assert scenarios[0]["measured_seconds"] > 0, (
        "the evidence must carry the scenario's measured task time"
    )


def test_profile_reading_keeps_the_complete_action_and_task_shape(
    snapshot: SnapshotAssertion,
) -> None:
    """A complete profile retains action identity and every measured task."""
    profile = ScenarioProfile(
        scenario="packages",
        actions=(
            ActionRecord(
                action="converge",
                ordinal=0,
                outcome="success",
                tasks=(
                    TaskRecord(0, "Install package", False, 1.25),
                    TaskRecord(1, "Restart service", True, 2.5),
                ),
                elapsed_seconds=4.0,
                summary_rows=2,
            ),
        ),
        process_seconds=10.0,
    )

    reading = profile_reading(profile)

    assert reading == snapshot(name="complete-profile-reading"), (
        "the complete reading must retain the full profile schema"
    )
    assert reading["process_seconds"] == pytest.approx(10.0), (
        "the reading must preserve the scenario process duration"
    )
    assert reading["actions"][0]["tasks"][1]["handler"] is True, (
        "the reading must preserve which task is a handler"
    )


def test_profile_reading_preserves_incomplete_and_unmeasured_values(
    snapshot: SnapshotAssertion,
) -> None:
    """Interrupted actions retain missing outcomes, clocks and task durations."""
    profile = ScenarioProfile(
        scenario="packages",
        actions=(
            ActionRecord(
                action="verify",
                ordinal=1,
                outcome=None,
                tasks=(
                    TaskRecord(0, "Check service", False, 0.5),
                    TaskRecord(1, "Wait for service", False, None),
                ),
                elapsed_seconds=None,
                summary_rows=None,
            ),
        ),
        process_seconds=3.0,
    )

    reading = profile_reading(profile)
    action = reading["actions"][0]

    assert reading == snapshot(name="incomplete-profile-reading"), (
        "the incomplete reading must retain the full profile schema"
    )
    assert action["outcome"] is None, "the interrupted action has no outcome"
    assert action["elapsed_seconds"] is None, "the interrupted action has no end time"
    assert action["tasks"][1]["seconds"] is None, (
        "an unclosed task must remain unmeasured rather than read as zero"
    )


def test_an_obstructed_evidence_path_is_reported_without_raising(
    tmp_path: Path,
) -> None:
    """A directory at the file path must be reported, not raised.

    This runs immediately after a gate whose status it must not replace, so
    the only acceptable outcome is a diagnostic and a continued exit. A
    directory occupying the output path fails consistently even as root.
    """
    directory = tmp_path / "obstructed"
    directory.mkdir()
    (directory / EVIDENCE_FILE_NAME).mkdir()
    diagnostic = write_evidence(
        directory,
        GateEvidence(readings=(), run_seconds=None, telemetry=TelemetryStatus.ABSENT),
    )

    assert diagnostic is not None, (
        "an unwritable directory must produce a bounded diagnostic"
    )


def test_the_step_summary_is_appended_not_replaced(tmp_path: Path) -> None:
    """Publishing must add to the run's summary rather than erase it.

    The sampler and the gate publish to the same file, so a summary step that
    truncated it would destroy the observations of the steps before it.
    """
    directory = log_directory(tmp_path)
    summary = tmp_path / "summary.md"
    summary.write_text("### Resource sampler\n\n")
    status = main(["--log-directory", str(directory), "--summary", str(summary)])
    written = summary.read_text()

    assert status == 0, "the reporting step must not change the exit status"
    assert written.startswith("### Resource sampler"), (
        "an earlier step's summary must survive"
    )
    assert "### Molecule scenario timings" in written, (
        "the timing summary must be appended to the run's summary"
    )


def test_a_reporting_problem_never_becomes_the_gate_s_status(tmp_path: Path) -> None:
    """The exit status must be zero even when nothing can be read.

    The workflow runs this step on ``if: always()`` after the gate. A
    non-zero exit here would be indistinguishable from the gate's own failure
    and could replace it.
    """
    status = main(["--log-directory", str(tmp_path / "absent")])

    assert status == 0, "a failed report must not stand in for a failed gate"


def test_no_retained_logs_is_reported_rather_than_rendered_as_zero(
    tmp_path: Path,
) -> None:
    """A directory with no logs must publish a statement, not an empty page.

    A reader meeting a summary of no scenarios has to be able to tell that
    nothing was retained from that nothing was measured.
    """
    summary = tmp_path / "summary.md"
    status = main([
        "--log-directory",
        str(tmp_path / "loose"),
        "--summary",
        str(summary),
    ])
    written = summary.read_text()

    assert status == 0, "an empty run must not fail the reporting step"
    assert "No scenario logs were retained" in written, (
        "an empty run must say so rather than render an empty table"
    )


def test_a_scenario_name_that_is_not_utf8_still_publishes(tmp_path: Path) -> None:
    """A filename the filesystem allows must not fail the summary.

    A log's name is bytes on disk, so one that is not valid UTF-8 reaches the
    reader as lone surrogates. Those cannot be encoded into the step summary,
    which is written as strict UTF-8, and the failure would land in the one
    step whose contract is that it never replaces the gate's exit status.
    """
    directory = log_directory(tmp_path)
    undecodable = directory / (
        b"molecule-scenario-\xff\xfe-rocky10.log".decode("utf-8", "surrogateescape")
    )
    undecodable.write_bytes(recorded(SUCCESS_CASE).encode())
    summary = tmp_path / "summary.md"
    status = main(["--log-directory", str(directory), "--summary", str(summary)])
    written = summary.read_text()

    assert status == 0, "an undecodable filename must not fail the reporting step"
    assert "### Molecule scenario timings" in written, (
        "the run's evidence must still be published"
    )


def test_a_duration_too_wide_to_convert_still_publishes(tmp_path: Path) -> None:
    """A log's strange duration must not fail the reporting step.

    The reader runs over logs a failed gate may have left part-written, and
    Python refuses to convert a duration field of more than 4,300 digits. An
    input it cannot parse must cost the summary that one figure and nothing
    else -- least of all the step's exit status.
    """
    wide = f"{'9' * 4301}:00:00.000"
    directory = log_directory(
        tmp_path,
        logs={
            SYSTEM: (
                "INFO     [demo > converge] Executing\n"
                "TASK [A task] ***\n"
                f"Monday 12 October 2026  10:46:02 +0200 ({wide}) 0:00:01.000\n"
                "TASKS RECAP ***\n"
                "A task ------------------------------------------- 1.00s\n"
                "INFO     [demo > converge] Executed: Successful\n"
            )
        },
    )
    summary = tmp_path / "summary.md"
    status = main(["--log-directory", str(directory), "--summary", str(summary)])
    written = summary.read_text()

    assert status == 0, "a duration the reader cannot convert must not fail it"
    assert "### Molecule scenario timings" in written, (
        "the rest of the run's evidence must still be published"
    )
    # The task was read; only its duration was not. Reporting the empty sum as
    # `0.0s` would say the scenario ran fast when nothing about it was measured.
    assert "0.0s" not in written, (
        "an unreadable duration must be published as unmeasured, not as zero"
    )
    assert "task timings" in written, (
        "the scenario must be reported as missing its task timings"
    )


def test_a_millisecond_count_too_large_for_a_float_still_publishes(
    tmp_path: Path,
) -> None:
    """Absurd telemetry must not fail the reporting step.

    ``elapsed_ms / 1000`` raises on a count a float cannot hold, and the
    telemetry file is written by a run that may have been killed part-way. The
    figure is simply not a measurement, so it is dropped and the run's other
    evidence is published.
    """
    directory = log_directory(
        tmp_path,
        telemetry=[
            telemetry_line(PACKAGES, elapsed_ms=10**400),
            run_telemetry_line(10**400),
        ],
    )
    summary = tmp_path / "summary.md"
    status = main(["--log-directory", str(directory), "--summary", str(summary)])
    written = summary.read_text()

    assert status == 0, "a duration too large for a float must not fail the step"
    assert "### Molecule scenario timings" in written, (
        "the run's evidence must still be published"
    )
    assert "- Run duration: unavailable" in written, (
        "the unusable figure must be reported as unavailable, not as a number"
    )


@pytest.mark.parametrize("case", [SUCCESS_CASE, FAILURE_CASE, INCOMPLETE_CASE])
def test_every_recorded_case_reaches_the_published_summary(
    tmp_path: Path, case: str
) -> None:
    """Each recorded transcript must survive the whole pipeline.

    The three shapes a real run takes -- a success, a failure and a run cut
    short -- are the cases a reader compares against, so each must render
    without a reporting error.
    """
    directory = log_directory(
        tmp_path,
        logs={SYSTEM: recorded(case)},
        telemetry=[telemetry_line(SYSTEM, elapsed_ms=91_200)],
    )
    summary = tmp_path / "summary.md"
    status = main(["--log-directory", str(directory), "--summary", str(summary)])
    written = summary.read_text()

    assert status == 0, f"{case} must not fail the reporting step"
    assert f"`{SYSTEM}`" in written, f"{case} must appear in the published summary"
