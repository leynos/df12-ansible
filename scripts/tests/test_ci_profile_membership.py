"""Keep partial-run scenario evidence separate from stale retained logs."""

import json
from pathlib import Path

import pytest
from ci_molecule_profile import collect_gate_evidence
from ci_molecule_profile_fixtures import (
    PACKAGES,
    RUN_SUFFIX,
    SYSTEM,
    log_directory,
    run_telemetry_line,
    start_telemetry_line,
    telemetry_line,
)
from ci_run_inventory import scenario_inventory
from molecule_profile_cases import SUCCESS_CASE, recorded
from molecule_scenario_telemetry import Operation, TelemetryEvent
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME
from molecule_scheduler_fake_logs import FakeLogSink, FakeLogStore
from molecule_scheduler_fakes import ScenarioSpec
from molecule_scheduler_simulation import Simulation


def test_a_missing_log_keeps_the_scenarios_terminal_evidence(tmp_path: Path) -> None:
    """A lost log must not erase the status and duration that survived."""
    directory = log_directory(
        tmp_path, telemetry=[telemetry_line(PACKAGES, elapsed_ms=12_000)]
    )
    (directory / f"{PACKAGES}.log").unlink()

    readings = collect_gate_evidence(directory).readings

    assert len(readings) == 1, "terminal evidence must retain a scenario with no log"
    assert readings[0].outcome == "success", "the recorded status must survive"
    assert readings[0].process_seconds == pytest.approx(12), (
        "the recorded process duration must survive"
    )
    assert not readings[0].profile.actions, "a lost log supplies no task evidence"


def test_an_interrupted_reused_directory_excludes_an_unopened_old_log(
    tmp_path: Path,
) -> None:
    """Only a scenario launched by this run may contribute retained tasks."""
    directory = log_directory(
        tmp_path,
        logs={PACKAGES: recorded(SUCCESS_CASE), SYSTEM: recorded(SUCCESS_CASE)},
        telemetry=[
            telemetry_line(SYSTEM, trace="ci-earlier"),
            start_telemetry_line(PACKAGES),
        ],
    )

    readings = collect_gate_evidence(directory, RUN_SUFFIX).readings

    assert [item.target for item in readings] == [PACKAGES], (
        "an old log not reopened by this run must not enter totals or rankings"
    )
    assert readings[0].profile.actions, "a matching start proves this log was reopened"


def test_a_wholly_traceless_fixture_still_reads_its_logs(tmp_path: Path) -> None:
    """Legacy fixtures keep task evidence without claiming traced provenance."""
    directory = log_directory(
        tmp_path,
        logs={PACKAGES: recorded(SUCCESS_CASE), SYSTEM: recorded(SUCCESS_CASE)},
        telemetry=[telemetry_line(PACKAGES, trace=None)],
    )

    assert [item.target for item in collect_gate_evidence(directory).readings] == [
        PACKAGES,
        SYSTEM,
    ], "the documented traceless fallback must retain every fixture log"


def test_a_same_trace_rerun_uses_only_its_latest_run_lifecycle(tmp_path: Path) -> None:
    """A repeated suffix must not resurrect earlier scenarios or durations."""
    run_start = json.dumps({
        "event": "start",
        "operation": "scheduler.run",
        "trace": RUN_SUFFIX,
    })
    directory = log_directory(
        tmp_path,
        logs={PACKAGES: recorded(SUCCESS_CASE), SYSTEM: recorded(SUCCESS_CASE)},
        telemetry=[
            run_start,
            telemetry_line(SYSTEM, elapsed_ms=90_000),
            run_telemetry_line(100_000),
            run_start,
            start_telemetry_line(PACKAGES),
        ],
    )

    evidence = collect_gate_evidence(directory)

    assert [item.target for item in evidence.readings] == [PACKAGES], (
        "the latest run start must exclude unopened logs from an earlier same-trace run"
    )
    assert evidence.run_seconds is None, (
        "an interrupted rerun has no terminal run duration"
    )
    assert scenario_inventory(directory) == (PACKAGES,), (
        "the fingerprint must describe the same current-run scenario membership"
    )


@pytest.mark.parametrize(
    "scenario", ["/private/host/path", "\udcff"], ids=["path", "surrogate"]
)
def test_malformed_membership_cannot_publish_an_arbitrary_path(
    tmp_path: Path, scenario: str
) -> None:
    """A malformed retained record must not widen bounded scenario identities."""
    directory = log_directory(tmp_path)
    (directory / TELEMETRY_FILE_NAME).write_text(
        json.dumps({
            "operation": "scenario.process",
            "event": "finish",
            "scenario": scenario,
            "trace": RUN_SUFFIX,
        }),
        encoding="utf-8",
    )

    evidence = collect_gate_evidence(directory)
    assert not evidence.readings, (
        "only bounded scheduler identities may establish current-run membership"
    )


def test_scenario_telemetry_follows_log_truncation() -> None:
    """Membership records cannot precede replacement of an earlier run's log."""
    simulation = Simulation([PACKAGES], [ScenarioSpec()])
    path = simulation.logs.path_for(PACKAGES)
    simulation.logs.contents[path] = ["earlier run"]
    emit = simulation.telemetry.emit

    def observe(event: TelemetryEvent) -> None:
        """Check retained log ownership at each emitted scenario event."""
        if event.operation == Operation.SCENARIO:
            assert "earlier run" not in simulation.log_text(PACKAGES), (
                "scenario membership must follow truncation of stale task evidence"
            )
        emit(event)

    simulation.telemetry.emit = observe

    assert simulation.run() == 0, "the scenario must finish successfully"
    assert simulation.telemetry.select(operation=Operation.SCENARIO), (
        "the observation must cover real scenario telemetry"
    )


def test_a_log_open_failure_establishes_no_scenario_membership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An untruncated stale log must not gain provenance from a storage error."""
    simulation = Simulation([PACKAGES], [ScenarioSpec()])
    path = simulation.logs.path_for(PACKAGES)
    simulation.logs.contents[path] = ["earlier run"]

    def fail_open(_store: FakeLogStore, _name: str) -> FakeLogSink:
        """Fail before truncating the retained log."""
        message = "cannot replace stale log"
        raise PermissionError(message)

    monkeypatch.setattr(FakeLogStore, "open_log", fail_open)

    with pytest.raises(PermissionError, match="cannot replace stale log"):
        simulation.run()

    assert not simulation.telemetry.select(operation=Operation.SCENARIO), (
        "storage failure must not emit a start or terminal membership record"
    )
    assert simulation.log_text(PACKAGES) == "earlier run", (
        "the case must retain stale evidence to exercise the provenance boundary"
    )
