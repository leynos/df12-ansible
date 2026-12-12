"""Check the destroy work one simulated run performs, and who owns it.

Failure and interruption leave instances behind, so the scheduler destroys the
affected scenarios before it exits. The contract is narrow: only an admitted
scenario that ended abnormally is cleaned up, a destroy the run owes is at
least attempted, each one runs under the suffix of the very scenario it
destroys rather than a shared or default name, and a scenario reports a cleanup
failure exactly when its own destroy target failed.

Cleanup is where a parallel scheduler is most likely to destroy the wrong
instance, so the ownership check compares the suffix recorded on the cleanup
with the suffix the scheduler assigned, not merely the target's name.
"""

import collections.abc as cabc

from molecule_scenario_telemetry import Outcome
from molecule_scheduler_child import Cleanup
from molecule_scheduler_contract_context import RunContract
from molecule_scheduler_contract_scripts import CLEANUP_FAILURE
from molecule_scheduler_contract_telemetry import started_cleanups
from molecule_scheduler_simulation import Simulation


def recorded_cleanups(simulation: Simulation) -> dict[str, Cleanup]:
    """Return the recorded cleanups keyed by cleanup target.

    A second teardown of the same cleanup target fails the calling test, so the
    exactly-once contract is checked by every caller of this helper.

    Returns
    -------
    dict[str, Cleanup]
        Cleanup recorded for each cleanup target.
    """
    recorded: dict[str, Cleanup] = {}
    for cleanup in simulation.cleanups:
        assert cleanup.target not in recorded, (  # ruff: ignore[assert] - test helper assertion
            f"{cleanup.target} must be cleaned up exactly once"
        )
        recorded[cleanup.target] = cleanup
    return recorded


def assert_cleanups(contract: RunContract) -> None:
    """Assert exactly-once cleanup under the affected scenario's own suffix."""
    expected = contract.expected_cleanup_targets()
    recorded = recorded_cleanups(contract.simulation)
    assert set(recorded) <= expected, (  # ruff: ignore[assert] - test helper assertion
        "only abnormal scenarios are cleaned up"
    )
    started = started_cleanups(contract.simulation)
    for cleanup_target in expected - set(recorded):
        assert cleanup_target in contract.simulation.start_failures, (  # ruff: ignore[assert] - test helper assertion
            f"{cleanup_target} must have been attempted"
        )
        assert cleanup_target in started, (  # ruff: ignore[assert] - test helper assertion
            f"{cleanup_target} must have emitted a cleanup start event"
        )
    assert_cleanup_ownership(contract, recorded)


def assert_cleanup_ownership(
    contract: RunContract,
    recorded: cabc.Mapping[str, Cleanup],
) -> None:
    """Assert each destroy ran under its own scenario's suffix and outcome."""
    owners = {
        contract.simulation.suffix_of(target): target for target in contract.admitted
    }
    for cleanup_target, cleanup in recorded.items():
        target = owning_scenario(contract, cleanup_target, cleanup)
        assert owners.get(cleanup.suffix) == target, (  # ruff: ignore[assert] - test helper assertion
            f"{cleanup_target} must destroy the instance its own scenario created"
        )
        assert_cleanup_matches_outcome(cleanup, target, contract.statuses[target])


def owning_scenario(
    contract: RunContract,
    cleanup_target: str,
    cleanup: Cleanup,
) -> str:
    """Return the scheduled scenario that owns one recorded cleanup.

    Returns
    -------
    str
        Scheduled target the cleanup's ordinal belongs to.
    """
    assert cleanup.ordinal >= 0, f"{cleanup_target} has no scenario"  # ruff: ignore[assert] - test helper assertion
    return contract.simulation.targets[cleanup.ordinal]


def assert_cleanup_matches_outcome(
    cleanup: Cleanup,
    target: str,
    status: str,
) -> None:
    """Assert a scenario reports a cleanup failure only when its destroy failed."""
    cleanup_failed = cleanup.outcome != Outcome.SUCCESS
    assert (status == CLEANUP_FAILURE) is cleanup_failed, (  # ruff: ignore[assert] - test helper assertion
        f"{target} must report a cleanup failure exactly when its destroy "
        f"target reported {cleanup.outcome}"
    )
