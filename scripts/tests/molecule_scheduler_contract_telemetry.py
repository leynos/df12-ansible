"""Check the bounded lifecycle telemetry one simulated run emits.

The scheduler emits a start and a finish event for every scenario process, and
the run's own counters say those events are the only ones an operator can be
given. Both must agree: every scheduled target owns exactly one identity, that
identity carries one finish event reporting the outcome of the status the
summary shows, a start event appears exactly when admission reached the target,
and every event reports the configured worker limit rather than a default.

Nothing here inspects a log path, a temporary directory, a command line, or an
exception message: the point of the contract is that the telemetry never
carries them, so the checks read the accepted schema fields only.
"""

import collections.abc as cabc

from molecule_scenario_policy import bounded_identifier
from molecule_scenario_telemetry import (
    Event,
    Operation,
    Outcome,
    TelemetryEvent,
    status_outcome,
)
from molecule_scheduler_contract_context import RunContract
from molecule_scheduler_simulation import Simulation


def assert_telemetry(contract: RunContract) -> None:
    """Assert one bounded start and finish event per scenario process."""
    grouped = contract.simulation.telemetry.by_identity(Operation.SCENARIO)
    assert set(grouped) == set(contract.simulation.targets), (  # ruff: ignore[assert] - test helper assertion
        "every target must own its telemetry identity"
    )
    assert_run_is_traced(contract)
    assert_bounded_worker_limit(contract)
    assert_run_depth(contract)
    assert_cleanups_name_their_scenario(contract)
    for target, events in grouped.items():
        assert_target_telemetry(contract, target, events)


def assert_run_is_traced(contract: RunContract) -> None:
    """Assert every event of one run carries that run's bounded identity."""
    events = contract.simulation.telemetry.events
    assert events, "a run must report some telemetry"  # ruff: ignore[assert] - test helper assertion
    trace = events[0].trace
    assert trace is not None, (  # ruff: ignore[assert] - test helper assertion
        "an event must carry the identity of the run it belongs to"
    )
    assert bounded_identifier(trace) == trace, (  # ruff: ignore[assert] - test helper assertion
        "the trace identity must be bounded like every other label"
    )
    assert {event.trace for event in events} == {trace}, (  # ruff: ignore[assert] - test helper assertion
        "every event of one run must share one trace identity"
    )


def assert_cleanups_name_their_scenario(contract: RunContract) -> None:
    """Assert a cleanup event names the scenario it tears down as its parent.

    A run that never cleans anything simply owns no cleanup events; when it
    does, each of them must hang from the scenario it belongs to rather than
    leaving a reader to guess the link from the ordinal it happens to share.
    """
    scheduled = [bounded_identifier(target) for target in contract.simulation.targets]
    for event in contract.simulation.telemetry.select(operation=Operation.CLEANUP):
        assert event.parent is not None, (  # ruff: ignore[assert] - test helper assertion
            "a cleanup must name the scenario it belongs to"
        )
        assert event.parent in scheduled, (  # ruff: ignore[assert] - test helper assertion
            f"a cleanup must hang from a scheduled scenario, not {event.parent!r}"
        )
        assert scheduled.index(event.parent) == event.ordinal, (  # ruff: ignore[assert] - test helper assertion
            "a cleanup must report the position of the scenario it belongs to"
        )


def assert_target_telemetry(
    contract: RunContract,
    target: str,
    events: cabc.Sequence[TelemetryEvent],
) -> None:
    """Assert one target's events are bounded, complete, and honest."""
    starts = [event for event in events if event.event == Event.START]
    finishes = [event for event in events if event.event == Event.FINISH]
    assert len(finishes) == 1, f"{target} must report exactly one finish event"  # ruff: ignore[assert] - test helper assertion
    assert_finished_outcome(target, finishes[0], contract.statuses[target])
    assert_start_events(contract, target, starts)


def assert_finished_outcome(
    target: str,
    finish: TelemetryEvent,
    status: str,
) -> None:
    """Assert a finish event reports the outcome of the target's status."""
    assert finish.outcome == status_outcome(status), (  # ruff: ignore[assert] - test helper assertion
        f"{target} must report the outcome of its {status} status"
    )


def assert_start_events(
    contract: RunContract,
    target: str,
    starts: cabc.Sequence[TelemetryEvent],
) -> None:
    """Assert a target reports a start event exactly when it was admitted."""
    if contract.is_admitted_target(target):
        assert [event.outcome for event in starts] == [Outcome.START], (  # ruff: ignore[assert] - test helper assertion
            f"{target} must report that it started"
        )
    else:
        assert starts == [], f"{target} never started"  # ruff: ignore[assert] - test helper assertion


def assert_bounded_worker_limit(contract: RunContract) -> None:
    """Assert every event of one run reports the configured worker limit.

    The limit belongs to the run rather than to the scenario operation, so the
    check reads the whole stream: a wrong or absent value on a scheduler,
    cleanup, or interrupt event fails here instead of passing because only
    scenario events were inspected.
    """
    events = contract.simulation.telemetry.events
    assert events, "a run must report some telemetry"  # ruff: ignore[assert] - test helper assertion
    for event in events:
        assert event.worker_limit == contract.simulation.jobs, (  # ruff: ignore[assert] - test helper assertion
            f"the {event.operation} {event.event} event must report the "
            f"configured worker limit"
        )


def assert_run_depth(contract: RunContract) -> None:
    """Assert the run events report the queue depth and the worker high-water.

    The start event reports every target as queued. The finish event reports
    the targets admission never reached, which must equal the targets without a
    start event, and a high-water mark no greater than the configured limit or
    the number of targets that started, and at least one when any started.
    """
    simulation = contract.simulation
    events = simulation.telemetry.select(operation=Operation.RUN)
    start = next(event for event in events if event.event is Event.START)
    finish = next(event for event in events if event.event is Event.FINISH)
    admitted = sum(contract.is_admitted_target(target) for target in simulation.targets)
    assert start.queue_depth == len(simulation.targets), (  # ruff: ignore[assert] - test helper assertion
        "the start event must report every target as queued"
    )
    assert finish.queue_depth == len(simulation.targets) - admitted, (  # ruff: ignore[assert] - test helper assertion
        "the finish event must report exactly the targets never admitted"
    )
    high_water = finish.active_high_water
    assert high_water is not None, (  # ruff: ignore[assert] - test helper assertion
        "the finish event must report the active-worker high-water mark"
    )
    assert min(admitted, 1) <= high_water <= min(simulation.jobs, admitted), (  # ruff: ignore[assert] - test helper assertion
        "the high-water mark must lie between one and the admissible ceiling"
    )


def started_cleanups(simulation: Simulation) -> set[str]:
    """Return the cleanup targets that reached their launch.

    A cleanup the run owes but that left no record is only excused by the
    cleanup contract when the scheduler actually tried to start it, so the
    contract reads that attempt from the same bounded stream rather than from
    the scripted input that caused it.

    Returns
    -------
    set[str]
        Bounded identities of cleanups that reported a start event.
    """
    return {
        event.scenario
        for event in simulation.telemetry.select(operation=Operation.CLEANUP)
        if event.event == Event.START and event.scenario is not None
    }
