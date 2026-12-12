"""Behavioural tests for the bounded Molecule scenario scheduler.

Every infrastructure effect reaches the scheduler through an injected runtime,
so these tests drive the real scheduling policy with the deterministic fakes in
:mod:`molecule_scheduler_simulation`. They assert the contracts ``make
molecule`` depends on: bounded concurrency, ordered admission, fail-fast
admission stopping, exactly-once cleanup under the suffix the scenario was
given, stable summary order, and the final exit status.

The Syrupy snapshots pin the success and failure output after durations,
suffixes, paths, and process ids have been normalised. The generated property
test that replays the same contracts across arbitrary scripts lives in
:mod:`test_molecule_scenario_scheduler_properties`, and the scheduler's answer
to an external signal is covered by
:mod:`test_molecule_scenario_scheduler_signals`.
"""

from molecule_scenario_policy import bounded_identifier
from molecule_scenario_telemetry import (
    Event,
    Operation,
    Outcome,
    status_outcome,
)
from molecule_scheduler_contract import (
    CLEANUP_FAILURE,
    FAIL,
    assert_scheduler_invariants,
    cleanup_specs,
    recorded_cleanups,
    scenario_targets,
)
from molecule_scheduler_fakes import ScenarioSpec
from molecule_scheduler_output import rendered, summary_rows
from molecule_scheduler_simulation import LOG_DIRECTORY, Simulation
from syrupy.assertion import SnapshotAssertion


def test_scheduler_bounds_concurrency_and_reports_success(
    snapshot: SnapshotAssertion,
) -> None:
    """Passing scenarios run at most ``--jobs`` at a time and report in order."""
    targets = scenario_targets(3)
    specs = [ScenarioSpec(duration=1, output_lines=2) for _ in targets]
    simulation = Simulation(targets, specs, jobs=2)

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == 0, "a healthy run must succeed"
    assert simulation.admitted_targets() == list(targets), (
        "every target must be admitted when nothing fails"
    )
    assert simulation.max_active == 2, "both configured workers must be used"
    assert not simulation.cleanups, "passing scenarios need no cleanup"
    assert rendered(simulation, status) == snapshot, (
        "the success output must match the snapshot"
    )


def test_scheduler_stops_admission_after_the_first_failure(
    snapshot: SnapshotAssertion,
) -> None:
    """A failure cleans up its own scenario exactly once and skips the rest."""
    targets = scenario_targets(4)
    specs = [
        ScenarioSpec(duration=1, output_lines=2),
        ScenarioSpec(duration=1, exit_code=7, output_lines=2),
        ScenarioSpec(duration=1, output_lines=2),
        ScenarioSpec(duration=1, output_lines=2),
    ]
    simulation = Simulation(targets, specs, jobs=2)

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == 7, "the first scenario failure must set the exit status"
    assert simulation.admitted_targets() == list(targets[:2]), (
        "queued scenarios must not be admitted after a failure"
    )
    cleanup = recorded_cleanups(simulation)[simulation.cleanup_target_for(targets[1])]
    assert cleanup.target == "molecule-cleanup-b", (
        "cleanup must use the failing scenario's own destroy target"
    )
    assert cleanup.suffix == simulation.suffix_of(targets[1]), (
        "cleanup must destroy the instance the failed scenario created"
    )
    assert cleanup.suffix != simulation.suffix_of(targets[0]), (
        "cleanup must not reuse another scenario's suffix"
    )
    assert "Explicit cleanup: molecule-cleanup-b" in simulation.log_text(targets[1]), (
        "the retained log must name the destroy target it used"
    )
    failure_marker_fallback = (
        "No recognised failure marker in "
        f"{simulation.log_path_for(targets[1])}; showing final tail only."
    )
    assert failure_marker_fallback in "\n".join(simulation.report.lines), (
        "generic simulated output must report the markerless-log fallback"
    )
    assert rendered(simulation, status) == snapshot, (
        "the failure output must match the snapshot"
    )


def test_cleanup_timeout_is_reported_as_a_cleanup_failure() -> None:
    """A destroy target that outlives its budget abandons the scenario."""
    targets = scenario_targets(3)
    specs = [ScenarioSpec(duration=1, exit_code=7, output_lines=1)] + [
        ScenarioSpec(duration=10, output_lines=1) for _ in targets[1:]
    ]
    simulation = Simulation(
        targets,
        specs,
        jobs=1,
        cleanup_specs=cleanup_specs(targets, timeouts=True),
    )

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == 7, "the scenario failure still sets the exit status"
    assert summary_rows(simulation)[targets[0]] == CLEANUP_FAILURE, (
        "a destroy target that times out must report a cleanup failure"
    )
    assert simulation.log_text(targets[0]).endswith(
        "Cleanup exceeded 600s and was killed.\n"
    ), "the retained log must record the abandoned teardown"
    cleanup = recorded_cleanups(simulation)[simulation.cleanup_target_for(targets[0])]
    assert cleanup.outcome == Outcome.TIMEOUT, (
        "the timeout must be recorded as the outcome"
    )
    finishes = [
        event
        for event in simulation.telemetry.select(operation=Operation.CLEANUP)
        if event.event == Event.FINISH
    ]
    assert [(event.outcome, event.exit_status) for event in finishes] == [
        (Outcome.TIMEOUT, 124)
    ], "cleanup telemetry must report the bounded timeout"


def test_unstartable_scenario_stops_admission_and_reports_failure() -> None:
    """A scenario that cannot start fails the run without leaking a child."""
    targets = scenario_targets(3)
    simulation = Simulation(
        targets,
        [ScenarioSpec(duration=1) for _ in targets],
        jobs=2,
        start_failures={targets[1]},
    )

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == 127, "an unstartable scenario must fail the run"
    assert simulation.admitted_targets() == list(targets[:1]), (
        "the unstartable scenario must not be recorded as admitted"
    )
    assert summary_rows(simulation)[targets[1]] == FAIL, (
        "a scenario that could not start must be reported as a failure"
    )
    assert simulation.log_text(targets[1]).startswith(
        f"Unable to start {targets[1]}:"
    ), "the retained log must explain why nothing started"
    finishes = simulation.telemetry.by_identity(Operation.SCENARIO)[targets[1]]
    assert [event.event for event in finishes] == [Event.FINISH], (
        "a scenario that never started must not report a start event"
    )
    assert finishes[0].exit_status == 127, (
        "the start failure must report the scheduler's exit status"
    )


def test_unstartable_cleanup_is_reported_as_a_cleanup_failure() -> None:
    """A destroy target that cannot start is reported instead of crashing."""
    targets = scenario_targets(2)
    specs = [ScenarioSpec(duration=1, exit_code=7), ScenarioSpec(duration=1)]
    cleanup_target = Simulation.cleanup_target_for(targets[0])
    simulation = Simulation(
        targets,
        specs,
        jobs=1,
        start_failures={cleanup_target},
    )

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == 7, "the scenario failure still sets the exit status"
    assert summary_rows(simulation)[targets[0]] == CLEANUP_FAILURE, (
        "a destroy target that cannot start must report a cleanup failure"
    )
    assert not simulation.cleanups, "a cleanup that never started is not recorded"
    assert "Cleanup could not start" in simulation.log_text(targets[0]), (
        "the retained log must explain why the destroy target never ran"
    )
    finishes = [
        event
        for event in simulation.telemetry.select(operation=Operation.CLEANUP)
        if event.event == Event.FINISH
    ]
    assert [(event.outcome, event.exit_status) for event in finishes] == [
        (Outcome.FAILURE, 127)
    ], "an unstartable cleanup must be reported as a failure"


def test_single_worker_runs_scenarios_one_at_a_time() -> None:
    """``MOLECULE_JOBS=1`` remains serial mode: no two scenarios overlap."""
    targets = scenario_targets(3)
    simulation = Simulation(
        targets,
        [ScenarioSpec(duration=2, output_lines=1) for _ in targets],
        jobs=1,
    )

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == 0, "a serial healthy run must still succeed"
    assert simulation.max_active == 1, "serial mode must never overlap scenarios"
    completion_ticks = [tick for _target, tick in simulation.completions]
    admission_ticks = [admission.tick for admission in simulation.admissions]
    assert len(admission_ticks) == len(targets), "every target must be admitted once"
    assert len(completion_ticks) == len(targets), "every target must complete once"
    for completion_tick, admission_tick in zip(
        completion_ticks, admission_ticks[1:], strict=False
    ):
        assert admission_tick >= completion_tick, (
            "the next scenario must wait for the previous one to finish"
        )


def test_telemetry_events_are_bounded_and_redacted() -> None:
    """No event carries a path, an argument, or unbounded exception text."""
    targets = scenario_targets(3)
    specs = [
        ScenarioSpec(duration=1, exit_code=7, output_lines=1),
        ScenarioSpec(duration=10, output_lines=1),
        ScenarioSpec(duration=1, exit_code=5, output_lines=1),
    ]
    simulation = Simulation(
        targets,
        specs,
        jobs=2,
        interrupts=(1,),
        cleanup_specs=cleanup_specs(targets, exit_code=1),
    )

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert simulation.telemetry.events, "a run must emit telemetry"
    for event in simulation.telemetry.events:
        line = event.render()
        assert str(LOG_DIRECTORY) not in line, "log paths must stay out"
        assert simulation.config().make not in line, "commands must stay out"
        assert "MOLECULE_INSTANCE_SUFFIX" not in line, "env keys must stay out"
        assert "--no-print-directory" not in line, "arguments must stay out"
        assert event.scenario is None or event.scenario.startswith("molecule-"), (
            "scenario identities must be bounded names"
        )


def test_a_path_shaped_target_reaches_telemetry_only_bounded() -> None:
    """A target carrying a path is bounded before the run emits any event."""
    (scheduled,) = scenario_targets(1)
    hostile = f"{scheduled}/../../../etc/passwd"
    simulation = Simulation(
        [hostile],
        [ScenarioSpec(duration=1, output_lines=1)],
        jobs=1,
    )

    status = simulation.run()

    assert status == 0, "a healthy run must succeed"
    assert simulation.admitted_targets() == [hostile], "the target must be admitted"
    assert list(simulation.telemetry.by_identity(Operation.SCENARIO)) == [
        bounded_identifier(hostile)
    ], "events must be keyed by the bounded identity, never the raw target"
    for event in simulation.telemetry.events:
        line = event.render()
        assert hostile not in line, f"the raw target reached the stream: {line}"
        assert "/" not in line, f"a path separator reached the stream: {line}"


def test_cleanup_failure_is_reported_through_the_summary_and_telemetry() -> None:
    """A failed destroy target names the affected scenario in the summary."""
    targets = scenario_targets(2)
    specs = [ScenarioSpec(duration=1, exit_code=9), ScenarioSpec(duration=1)]
    simulation = Simulation(
        targets,
        specs,
        jobs=1,
        cleanup_specs=cleanup_specs(targets, exit_code=1),
    )

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == 9, "the scenario failure still sets the exit status"
    assert summary_rows(simulation)[targets[0]] == CLEANUP_FAILURE, (
        "the failed destroy target must report a cleanup failure"
    )
    cleanup_finishes = [
        event
        for event in simulation.telemetry.select(operation=Operation.CLEANUP)
        if event.event == Event.FINISH
    ]
    assert [(event.outcome, event.exit_status) for event in cleanup_finishes] == [
        (Outcome.FAILURE, 1)
    ], "cleanup telemetry must report the destroy process failure"
    finish = simulation.telemetry.by_identity(Operation.SCENARIO)[targets[0]][-1]
    assert finish.outcome == Outcome.CLEANUP_FAILURE, (
        "the scenario outcome must report the cleanup failure"
    )
    assert status_outcome(CLEANUP_FAILURE) == Outcome.CLEANUP_FAILURE, (
        "the display status must map onto the cleanup-failure outcome"
    )
