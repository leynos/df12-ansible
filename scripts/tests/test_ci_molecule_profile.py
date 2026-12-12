"""How one run's evidence is read out of the directory a gate leaves behind.

Everything here works in a temporary directory that stands in for the one a
gate leaves behind: scenario logs with names the scheduler chose, and the
telemetry file it wrote beside them. Nothing reads the developer's own log
directory, starts a scheduler, or touches a service -- the question is what
the reader makes of evidence that already exists, including evidence that is
incomplete, because a failed gate is exactly when it is read.

What the reader then *publishes* from that evidence is covered separately, in
:mod:`test_ci_molecule_profile_reporting`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ci_molecule_profile import collect_gate_evidence, run_identity
from ci_molecule_profile_fixtures import (
    PACKAGES,
    RUN_SUFFIX,
    SYSTEM,
    log_directory,
    run_telemetry_line,
    telemetry_line,
)
from molecule_profile_cases import FAILURE_CASE, INCOMPLETE_CASE, SUCCESS_CASE, recorded
from molecule_scenario_telemetry import Outcome
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME


def test_a_successful_run_is_read_into_both_durations(tmp_path: Path) -> None:
    """A complete run must yield scenario and run durations, and task time."""
    directory = log_directory(
        tmp_path,
        telemetry=[
            telemetry_line(PACKAGES, elapsed_ms=214_500),
            run_telemetry_line(305_700),
        ],
    )
    evidence = collect_gate_evidence(directory)

    assert evidence.run_seconds == pytest.approx(305.7), (
        "the scheduler's own run duration must be read from its telemetry"
    )
    assert len(evidence.readings) == 1, "one retained log must yield one reading"
    assert evidence.readings[0].process_seconds == pytest.approx(214.5), (
        "the scenario's process duration must be paired with its log"
    )
    assert evidence.readings[0].profile.measured_seconds > 0, (
        "the log's task timings must be read too"
    )


def test_telemetry_is_keyed_to_the_log_it_describes(tmp_path: Path) -> None:
    """Each record must attach to the target whose log it names.

    The telemetry's scenario field carries the scheduled target, which is also
    the log's stem. Keying on anything else -- Molecule's own scenario name,
    say -- would attach one scenario's duration to another's tasks, which is
    the one misattribution a report about time cannot make.
    """
    directory = log_directory(
        tmp_path,
        logs={PACKAGES: recorded(SUCCESS_CASE), SYSTEM: recorded(FAILURE_CASE)},
        telemetry=[
            telemetry_line(PACKAGES, elapsed_ms=10_000),
            telemetry_line(SYSTEM, elapsed_ms=20_000, outcome=Outcome.FAILURE),
        ],
    )
    by_target = {
        reading.target: reading for reading in collect_gate_evidence(directory).readings
    }

    assert by_target[PACKAGES].process_seconds == pytest.approx(10.0), (
        "the first scenario must carry its own duration"
    )
    assert by_target[SYSTEM].process_seconds == pytest.approx(20.0), (
        "the second scenario must carry its own duration, not the first's"
    )
    assert by_target[SYSTEM].outcome == "failure", (
        "each scenario must carry its own recorded outcome"
    )


def test_an_absent_telemetry_file_leaves_timings_available(tmp_path: Path) -> None:
    """A run with no telemetry must still report the task timings it has.

    Telemetry is the bounded stream; the logs are the primary evidence. A
    missing stream must cost the summary its scenario durations and nothing
    else.
    """
    directory = log_directory(tmp_path)
    evidence = collect_gate_evidence(directory)

    assert evidence.run_seconds is None, "no telemetry means no run duration to report"
    assert evidence.readings[0].profile.actions, (
        "the log's task timings must survive a missing telemetry file"
    )
    assert evidence.readings[0].outcome is None, (
        "a scenario with no telemetry record has no recorded outcome"
    )


def test_a_partially_written_telemetry_file_keeps_every_complete_record(
    tmp_path: Path,
) -> None:
    """A truncated final line must not discard the records before it.

    An interrupted run leaves exactly this: complete records and one line the
    signal cut in half. The records that survive are evidence and have to be
    reported.
    """
    directory = log_directory(tmp_path)
    (directory / TELEMETRY_FILE_NAME).write_text(
        telemetry_line(PACKAGES, elapsed_ms=1000) + '\n{"event": "finish", "opera',
        encoding="utf-8",
    )
    evidence = collect_gate_evidence(directory)

    assert evidence.readings[0].process_seconds == pytest.approx(1.0), (
        "a complete record must survive the truncated line after it"
    )


def test_a_scenario_that_failed_part_way_is_still_reported(tmp_path: Path) -> None:
    """An incomplete scenario must appear with its measurements marked missing."""
    directory = log_directory(
        tmp_path,
        logs={SYSTEM: recorded(INCOMPLETE_CASE)},
        telemetry=[telemetry_line(SYSTEM, outcome=Outcome.FAILURE, elapsed_ms=91_200)],
    )
    reading = collect_gate_evidence(directory).readings[0]

    assert reading.profile.interrupted_actions, (
        "the interrupted action must be readable from the retained log"
    )
    assert reading.profile.unmeasured_seconds is None, (
        "unattributed time must not be derived from a partial measurement"
    )
    assert reading.process_seconds == pytest.approx(91.2), (
        "the scenario's own duration is still measured"
    )


def test_a_retried_scenario_reports_how_it_finally_ended(tmp_path: Path) -> None:
    """The last finishing record for a target must win.

    A scenario that was re-admitted writes a second terminal record. Reporting
    the first would describe an attempt rather than the run.
    """
    directory = log_directory(
        tmp_path,
        telemetry=[
            telemetry_line(PACKAGES, outcome=Outcome.FAILURE, elapsed_ms=5000),
            telemetry_line(PACKAGES, outcome=Outcome.SUCCESS, elapsed_ms=9000),
        ],
    )
    reading = collect_gate_evidence(directory).readings[0]

    assert reading.outcome == "success", (
        "the last terminal record must decide the reported outcome"
    )
    assert reading.process_seconds == pytest.approx(9.0), (
        "the last terminal record must decide the reported duration"
    )


def test_an_unreadable_log_directory_yields_no_readings(tmp_path: Path) -> None:
    """A directory that does not exist must report nothing rather than raise.

    The reporting step runs after a gate that may have failed before it
    created its log directory at all.
    """
    readings = collect_gate_evidence(tmp_path / "absent").readings

    assert not readings, "an absent log directory must yield no readings"


def test_a_terminal_record_with_no_outcome_reports_it_as_missing(
    tmp_path: Path,
) -> None:
    """An absent ``outcome`` must read as no status, not as the status "None".

    The reader has to accept a part-written or malformed line, because an
    interrupted run leaves exactly that. A terminal record that names a
    scenario and a duration but carries no ``outcome`` is still a measurement
    of that duration, so the duration is reported and the status is not:
    rendering ``str(None)`` would print the word ``None`` in the status column
    and, worse, satisfy ``ScenarioReading.outcome is not None``, so the
    summary would stop listing the status as missing evidence.
    """
    directory = log_directory(
        tmp_path, telemetry=[telemetry_line(PACKAGES, elapsed_ms=4000)]
    )
    telemetry = directory / TELEMETRY_FILE_NAME
    record = json.loads(telemetry.read_text())
    del record["outcome"]
    telemetry.write_text(json.dumps(record) + "\n", encoding="utf-8")

    reading = collect_gate_evidence(directory).readings[0]

    assert reading.outcome is None, (
        "a record with no outcome must report an unavailable status"
    )
    assert reading.process_seconds == pytest.approx(4.0), (
        "the same record's duration is still a measurement and must survive"
    )


def test_a_log_that_cannot_be_read_is_still_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A log present but unreadable must still appear in the summary.

    A reader needs to see that the scenario ran and that its evidence did not
    survive, rather than not seeing the scenario at all.
    """
    directory = log_directory(tmp_path)
    only = directory / f"{PACKAGES}.log"
    original = Path.read_text

    def read_text(
        path: Path, encoding: str | None = None, errors: str | None = None
    ) -> str:
        """Fail reads of the log, which permission bits cannot do for root."""
        if path == only:
            message = "unreadable log"
            raise PermissionError(message)
        return original(path, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", read_text)
    readings = collect_gate_evidence(directory).readings

    assert [item.target for item in readings] == [PACKAGES], (
        "an unreadable log must still be reported as a scenario that ran"
    )
    assert not readings[0].profile.actions, (
        "an unreadable log has no task timings to report"
    )


def test_a_duration_too_wide_to_convert_is_read_as_unmeasured(
    tmp_path: Path,
) -> None:
    """A log's strange duration must not fail the reader.

    Python refuses to convert a run of more than 4,300 digits, so a duration
    field of that width raises rather than parsing. The reader has to survive
    it: this runs after a gate that may have failed part-way through writing a
    log, and its exit status must stay the gate's own. The task is read as
    unmeasured, which is what a duration that cannot be believed is.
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
    readings = collect_gate_evidence(directory).readings

    assert [reading.target for reading in readings] == [SYSTEM], (
        "a duration the reader cannot convert must not discard the scenario"
    )
    assert readings[0].profile.measured_seconds == pytest.approx(0.0), (
        "a duration that cannot be believed must be read as no measurement"
    )
    assert readings[0].profile.has_task_timings, (
        "the task was still recorded, and the evidence must say so"
    )
    assert not readings[0].profile.has_measured_tasks, (
        "a task whose duration was unreadable must not count as measured"
    )


def test_a_millisecond_count_too_large_for_a_float_is_treated_as_unmeasured(
    tmp_path: Path,
) -> None:
    """Absurd telemetry must leave the duration unmeasured, not crash.

    ``elapsed_ms / 1000`` raises on a count a float cannot hold, and the
    telemetry file is written by a run that may have been killed part-way. A
    figure that far outside a real gate's life is not a measurement, so the
    scenario keeps its timings and reports no process duration.
    """
    directory = log_directory(
        tmp_path,
        telemetry=[
            telemetry_line(PACKAGES, elapsed_ms=10**400),
            run_telemetry_line(10**400),
        ],
    )
    evidence = collect_gate_evidence(directory)

    assert evidence.run_seconds is None, (
        "a run duration too large for a float must read as unavailable"
    )
    assert evidence.readings[0].process_seconds is None, (
        "a scenario duration too large for a float must read as unavailable"
    )
    assert evidence.readings[0].profile.measured_seconds > 0, (
        "the log's own timings must be unaffected by the telemetry beside it"
    )


class TestRunIdentity:
    """The identity a read is filtered by is the one the caller names."""

    def test_a_named_suffix_wins_over_the_directory_name(self) -> None:
        """The run the caller names must decide which records are read.

        The workflow chooses the log directory, so its name is not authority
        for what a run was. The suffix the caller passes is.
        """
        identity = run_identity(Path("/logs/other-run"), RUN_SUFFIX)

        assert identity == RUN_SUFFIX, (
            "the suffix the caller resolved must decide the run identity, not "
            "the name of a directory the workflow chose"
        )

    def test_the_directory_name_is_the_fallback(self) -> None:
        """A caller that names no suffix must still identify the run.

        The Makefile names the directory with the run suffix, so a local
        invocation that passes only a directory still reads its own records.
        """
        identity = run_identity(Path(f"/logs/{RUN_SUFFIX}"), None)

        assert identity == RUN_SUFFIX, (
            "a run with no explicit suffix must be identified by the "
            "directory the Makefile named after it"
        )

    def test_a_path_with_no_name_establishes_no_identity(self) -> None:
        """A root path must yield no identity rather than an empty one.

        An empty identity would filter every record out while looking like a
        run that matched none, and the caller could not tell that apart from a
        run whose telemetry is simply missing.
        """
        assert run_identity(Path("/"), None) is None, (
            "a directory path with no name component must establish no run identity"
        )


def test_unreadable_telemetry_does_not_publish_stale_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreadable existing file cannot establish the logs' current run."""
    directory = log_directory(tmp_path, telemetry=[])
    telemetry = directory / TELEMETRY_FILE_NAME
    telemetry.write_text("{}\n", encoding="utf-8")
    original = Path.read_text

    def read_text(
        path: Path, encoding: str | None = None, errors: str | None = None
    ) -> str:
        """Fail reads of telemetry while preserving other file reads."""
        if path == telemetry:
            message = "unreadable telemetry"
            raise PermissionError(message)
        return original(path, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", read_text)
    evidence = collect_gate_evidence(directory)
    assert not evidence.readings, "unproven logs must not become current readings"
    assert evidence.run_seconds is None, "unproven run duration must be unavailable"


def test_invalid_telemetry_does_not_publish_stale_logs(tmp_path: Path) -> None:
    """Corrupt bytes cannot make current-run membership appear traceless."""
    directory = log_directory(tmp_path, telemetry=[])
    (directory / TELEMETRY_FILE_NAME).write_bytes(b"\xff")
    assert not collect_gate_evidence(directory).readings, (
        "undecodable telemetry cannot establish log provenance"
    )


def test_corrupt_telemetry_does_not_publish_stale_logs(tmp_path: Path) -> None:
    """Malformed telemetry cannot establish that retained logs are current."""
    directory = log_directory(tmp_path, telemetry=[])
    (directory / TELEMETRY_FILE_NAME).write_text(
        run_telemetry_line(7000, trace=None) + "\n{broken", encoding="utf-8"
    )
    evidence = collect_gate_evidence(directory)
    assert not evidence.readings, "unproven logs must not become current readings"
    assert evidence.run_seconds is None, "unproven run duration must be unavailable"
