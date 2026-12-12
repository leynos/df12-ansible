"""Check the status every scheduled target reports, and the run's exit status.

Admission decides what a target can report: a scenario that ran reports PASS,
FAIL, or a cancellation, and one admission never reached reports SKIP or
CANCEL. The run's own exit status is decided from those same recorded outcomes,
so it is derived here, where it cannot drift away from the statuses that decide
it.
"""

from molecule_scheduler_contract_context import RunContract
from molecule_scheduler_contract_scripts import (
    ADMITTED_STATUSES,
    CANCEL,
    CLEANUP_FAILURE,
    FAIL,
    UNADMITTED_STATUSES,
)


def assert_statuses(contract: RunContract) -> None:
    """Assert one terminal status per target, matching its admission."""
    assert set(contract.statuses) == set(contract.simulation.targets), (  # ruff: ignore[assert] - test helper assertion
        "every target needs one status"
    )
    for target in contract.simulation.targets:
        status = contract.statuses[target]
        if target in contract.simulation.start_failures:
            assert_start_failure_status(target, status)
        elif contract.is_admitted_target(target):
            assert_admitted_target_status(contract, target, status)
        else:
            assert_unadmitted_target_status(contract, target, status)
    assert_killed_statuses(contract)


def assert_start_failure_status(target: str, status: str) -> None:
    """Assert a scenario whose process could not start reports FAIL."""
    assert status == FAIL, f"{target} could not start, so it must fail"  # ruff: ignore[assert] - test helper assertion


def assert_admitted_target_status(
    contract: RunContract, target: str, status: str
) -> None:
    """Assert an admitted scenario reports a status its admission allows."""
    assert status in ADMITTED_STATUSES, f"{target} reported {status}"  # ruff: ignore[assert] - test helper assertion
    assert status != CANCEL or contract.is_interrupted(), (  # ruff: ignore[assert] - test helper assertion
        f"{target} cannot be cancelled without an interruption"
    )


def assert_unadmitted_target_status(
    contract: RunContract, target: str, status: str
) -> None:
    """Assert a target admission never reached reports the matching status."""
    assert status in UNADMITTED_STATUSES, f"{target} was never started"  # ruff: ignore[assert] - test helper assertion
    assert (status == CANCEL) is contract.is_interrupted(), (  # ruff: ignore[assert] - test helper assertion
        f"{target} must be cancelled only after an interruption"
    )


def assert_killed_statuses(contract: RunContract) -> None:
    """Assert every signalled target reports a terminal cancellation."""
    for target in contract.simulation.killed_targets():
        assert contract.statuses[target] in {CANCEL, CLEANUP_FAILURE}, (  # ruff: ignore[assert] - test helper assertion
            f"{target} was signalled but reported {contract.statuses[target]}"
        )


def expected_exit_status(contract: RunContract) -> int:
    """Return the exit status the scheduler's contract requires.

    An interruption outranks a scenario failure: the scheduler reports
    ``128 + signal`` so a cancelled run is never mistaken for a passing one.
    Otherwise a scenario that could not start decides, because admission stops
    at the first such failure, and failing that the first collected scenario
    failure decides, which is the code the operator needs in order to reproduce
    it.

    Returns
    -------
    int
        Expected exit status for the simulated run.
    """
    signals = contract.simulation.delivered_signals
    if signals:
        return 128 + signals[-1]
    if scenario_failed_to_start(contract):
        return 127
    return first_failed_scenario_status(contract)


def scenario_failed_to_start(contract: RunContract) -> bool:
    """Return whether a scheduled scenario process could not be started.

    Only a *scenario* that fails to start decides the run's exit status: the
    scheduler stops admission at that point. A destroy target that cannot start
    is recorded as a cleanup failure and leaves the run status to the
    scenarios, so it must not be mistaken for the same event.

    Returns
    -------
    bool
        ``True`` when at least one scheduled scenario never started.
    """
    return any(
        target in contract.simulation.start_failures
        for target in contract.simulation.targets
    )


def first_failed_scenario_status(contract: RunContract) -> int:
    """Return the exit status of the first collected scenario failure.

    Returns
    -------
    int
        Status the first failed scenario reported, or ``0`` when every
        collected scenario succeeded.
    """
    ordinals = {
        target: ordinal for ordinal, target in enumerate(contract.simulation.targets)
    }
    for target, _tick in contract.simulation.completions:
        exit_code = contract.simulation.spec_for(ordinals[target]).exit_code
        if exit_code:
            return exit_code
    return 0
