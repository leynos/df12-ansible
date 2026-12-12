"""Behavioural tests for how the scheduler answers external signals.

A signal can arrive between two scheduling iterations or while an admission is
starting its child, and a cancelled run must never report the scenarios it
abandoned as passing. The Syrupy snapshots pin the cancellation and escalation
output after durations, suffixes, paths, and process ids have been normalised.
"""

import pytest
from molecule_scheduler_contract import (
    FIRST_SIGNAL_STATUS,
    PASS,
    SECOND_SIGNAL_STATUS,
    SIGKILL,
    assert_scheduler_invariants,
    recorded_cleanups,
    scenario_targets,
)
from molecule_scheduler_fakes import INTERRUPT_SIGNALS, ScenarioSpec
from molecule_scheduler_output import rendered, summary_rows
from molecule_scheduler_simulation import Simulation
from syrupy.assertion import SnapshotAssertion


def test_scheduler_cancels_active_scenarios_before_exiting(
    snapshot: SnapshotAssertion,
) -> None:
    """An interrupted run cancels each active scenario under its own suffix."""
    targets = scenario_targets(4)
    specs = [ScenarioSpec(duration=10, output_lines=1) for _ in targets]
    simulation = Simulation(targets, specs, jobs=2, interrupts=(2,))

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == FIRST_SIGNAL_STATUS, "a cancelled run must report 128 + signal"
    assert simulation.admitted_targets() == list(targets[:2]), (
        "queued scenarios must not be admitted after a signal"
    )
    assert simulation.killed_targets() == set(targets[:2]), (
        "every active scenario must receive the forwarded signal"
    )
    cleanups = recorded_cleanups(simulation)
    assert set(cleanups) == {
        simulation.cleanup_target_for(target) for target in targets[:2]
    }, "every cancelled scenario must be cleaned up"
    suffixes = {cleanup.suffix for cleanup in cleanups.values()}
    assert suffixes == {simulation.suffix_of(target) for target in targets[:2]}, (
        "each cancelled scenario must be destroyed under its own suffix"
    )
    assert rendered(simulation, status) == snapshot, (
        "the cancellation output must match the snapshot"
    )


def test_signal_handled_between_admissions_stops_the_rest_of_the_burst() -> None:
    """An interrupt recorded mid-burst must stop the remaining admissions.

    A handler runs at an arbitrary bytecode boundary, so a signal can arrive
    after the scheduler has decided to fill its free slots but before it has
    started them all. The signal here lands inside the first admission, the
    only place a tick-driven interrupt cannot reach: without a terminal check
    between starts, every remaining slot starts a child that the run then
    cancels, each at the cost of a full container lifecycle.
    """
    targets = scenario_targets(3)
    specs = [ScenarioSpec(duration=50, output_lines=1) for _ in targets]
    simulation = Simulation(
        targets,
        specs,
        jobs=3,
        admission_signals={0: INTERRUPT_SIGNALS[0]},
    )

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == FIRST_SIGNAL_STATUS, "an interrupted run must report 128 + signal"
    assert simulation.admitted_targets() == list(targets[:1]), (
        "no further scenario may start once the interrupt is recorded"
    )
    assert simulation.killed_targets() == set(targets[:1]), (
        "the child whose start the interrupt interrupted must still receive it"
    )
    assert summary_rows(simulation)[targets[0]] != PASS, (
        "the cancelled scenario must not be reported as passing"
    )


def test_second_interrupt_escalates_to_sigkill(snapshot: SnapshotAssertion) -> None:
    """A scenario that ignores SIGTERM is escalated to SIGKILL and still reaped."""
    targets = scenario_targets(2)
    specs = [
        ScenarioSpec(duration=50, output_lines=1, survives_signal=True) for _ in targets
    ]
    simulation = Simulation(targets, specs, jobs=2, interrupts=(1, 4))

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == SECOND_SIGNAL_STATUS, "the last signal must set the exit status"
    escalations = [signum for _pid, signum in simulation.forwards if signum == SIGKILL]
    assert len(escalations) == len(targets), (
        "the escalation must reach every stubborn process group"
    )
    assert rendered(simulation, status) == snapshot, (
        "the escalation output must match the snapshot"
    )


@pytest.mark.parametrize(
    ("interrupts", "expected"),
    [
        ((), 0),
        ((1,), FIRST_SIGNAL_STATUS),
        ((1, 3), SECOND_SIGNAL_STATUS),
    ],
)
def test_interrupted_runs_never_report_success(
    interrupts: tuple[int, ...],
    expected: int,
) -> None:
    """Every interruption outranks the passing scenarios it cancels."""
    targets = scenario_targets(2)
    simulation = Simulation(
        targets,
        [ScenarioSpec(duration=2, output_lines=1) for _ in targets],
        jobs=2,
        interrupts=interrupts,
    )

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert status == expected, "the interruption must decide the exit status"
    assert status == 0 or summary_rows(simulation)[targets[0]] != PASS, (
        "a cancelled run must not report a passing scenario"
    )
