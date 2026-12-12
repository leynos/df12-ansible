"""Check that every scenario keeps a log of what actually happened to it.

Concurrent scenarios write into one run directory, so each must own a
distinctly named log under the run's log directory rather than sharing a name
with a scenario running beside it. That log is also where an operator learns
why a scenario did not produce a result, so the scheduler must record a
scenario that could not start and a target that admission stopped short of; the
summary alone cannot distinguish the two.
"""

from pathlib import PurePosixPath

from molecule_scheduler_contract_context import RunContract
from molecule_scheduler_simulation import LOG_DIRECTORY


def assert_logs(contract: RunContract) -> None:
    """Assert every scenario retains its own log of its own outcome."""
    assert_log_paths_are_private(contract)
    for target in contract.simulation.targets:
        if target in contract.simulation.start_failures:
            assert_start_failure_recorded(contract, target)
        elif not contract.is_admitted_target(target):
            assert_unadmitted_status_recorded(contract, target)


def assert_log_paths_are_private(contract: RunContract) -> None:
    """Assert each target keeps its own uniquely named log in the run directory."""
    paths = set(contract.simulation.logs.contents)
    expected = {
        contract.simulation.log_path_for(target)
        for target in contract.simulation.targets
    }
    assert paths == expected, (  # ruff: ignore[assert] - test helper assertion
        "each scenario must retain its own log"
    )
    assert all(  # ruff: ignore[assert] - test helper assertion
        PurePosixPath(path).parent == LOG_DIRECTORY for path in paths
    ), "every retained log must live in the run's log directory"


def assert_start_failure_recorded(contract: RunContract, target: str) -> None:
    """Assert a scenario whose process could not start recorded why."""
    assert contract.simulation.log_text(target).startswith(  # ruff: ignore[assert] - test helper assertion
        f"Unable to start {target}:"
    ), f"{target} must record why it could not start"


def assert_unadmitted_status_recorded(contract: RunContract, target: str) -> None:
    """Assert a target admission never reached recorded that it did not run."""
    status = contract.statuses[target]
    assert contract.simulation.log_text(target).startswith(f"{status}:"), (  # ruff: ignore[assert] - test helper assertion
        f"{target} must record that admission stopped"
    )
