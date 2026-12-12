"""Check what the scheduler admits, how much of it, and when it stops.

The scheduler walks the scheduled targets in order, keeps at most one scenario
running per configured worker, gives each scenario its own instance suffix, and
stops admitting new work as soon as a scenario fails to start, a scenario
fails, or an operator interrupts the run. Those promises are what make a
parallel run both reproducible and interruptible, so they are checked together
here against the admissions the simulation recorded.

Stopping is checked from the recorded ticks rather than from the summary: a
tick shows *when* admission stopped, which is the property that fails when a
worker keeps pulling queued scenarios after the run has already decided to
stop.
"""

from molecule_scheduler_contract_context import RunContract
from molecule_scheduler_simulation import Simulation


def assert_bounded_admission(contract: RunContract) -> None:
    """Assert the scheduler admitted an ordered, bounded, independent set."""
    admitted = contract.admitted
    eligible = tuple(contract.simulation.targets)[: len(admitted)]
    assert admitted == eligible, (  # ruff: ignore[assert] - test helper assertion
        "admission must follow scheduled order"
    )
    assert admitted, "the scheduler must admit at least one scenario"  # ruff: ignore[assert] - test helper assertion
    assert contract.simulation.active == 0, (  # ruff: ignore[assert] - test helper assertion
        "no scenario may still run when the run ends"
    )
    assert contract.simulation.max_active <= contract.simulation.jobs, (  # ruff: ignore[assert] - test helper assertion
        "concurrency must stay bounded"
    )
    suffixes = [contract.simulation.suffix_of(target) for target in admitted]
    assert len(set(suffixes)) == len(suffixes), (  # ruff: ignore[assert] - test helper assertion
        "no two scenarios share a suffix"
    )


def assert_admission_stopped(contract: RunContract) -> None:
    """Assert admission never outlives the failure or signal that stopped it."""
    ordinals = start_failure_ordinals(contract.simulation)
    if ordinals:
        assert_start_failure_stopped_admission(contract, ordinals)
        return
    assert_outcome_stopped_admission(contract)


def start_failure_ordinals(simulation: Simulation) -> list[int]:
    """Return the positions of the scheduled scenarios that could not start.

    Returns
    -------
    list[int]
        Ordinals, in scheduled order, of the targets whose process never
        started.
    """
    return [
        ordinal
        for ordinal, target in enumerate(simulation.targets)
        if target in simulation.start_failures
    ]


def assert_start_failure_stopped_admission(
    contract: RunContract,
    ordinals: list[int],
) -> None:
    """Assert no queued scenario was admitted after one failed to start."""
    admitted = contract.simulation.admitted_targets()
    assert len(admitted) <= min(ordinals), (  # ruff: ignore[assert] - test helper assertion
        "queued scenarios must not be admitted after one fails to start"
    )


def assert_outcome_stopped_admission(contract: RunContract) -> None:
    """Assert admission stopped at the first collected failure or signal."""
    stop_ticks = contract.failure_stop_ticks()
    if not stop_ticks:
        assert_healthy_run_admitted_everything(contract)
        return
    assert_admission_precedes_stop_tick(contract, min(stop_ticks))


def assert_healthy_run_admitted_everything(contract: RunContract) -> None:
    """Assert a run with nothing to stop it admitted every target."""
    admitted = contract.simulation.admitted_targets()
    assert admitted == list(contract.simulation.targets), (  # ruff: ignore[assert] - test helper assertion
        "an uninterrupted, healthy run must admit every target"
    )


def assert_admission_precedes_stop_tick(contract: RunContract, stop_tick: int) -> None:
    """Assert no scenario was admitted at or after the stopping tick."""
    admitted_after = [
        admission.tick
        for admission in contract.simulation.admissions
        if admission.tick > stop_tick
    ]
    assert admitted_after == [], (  # ruff: ignore[assert] - test helper assertion
        "admission must stop once the run fails or is interrupted"
    )
