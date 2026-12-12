"""Check every contract one simulated scheduler run must satisfy.

``make molecule`` depends on a fixed set of promises: admission follows
scheduled order, concurrency stays bounded, a failure or an interruption stops
further admission, each scenario is destroyed exactly once under the suffix it
was given, every scenario retains its own log, the summary is stable, and the
run reports an exit status that matches its outcome.

Each promise is owned by the module that checks it, so one can be read and
changed without the others: ``molecule_scheduler_contract_admission`` covers
what admission starts and when it stops, ``..._statuses`` the outcomes each
target records, ``..._telemetry`` the events the run emits, ``..._cleanup`` the
destroy work, and ``..._logs`` what an operator can read afterwards. This
module composes them over one
:class:`~molecule_scheduler_contract_context.RunContract` — the admission list,
the statuses and the simulation bound together, so a check cannot pair one
run's statuses with another run's admissions — and re-exports the vocabulary
and scripted inputs the example tests and the generated property test share.
"""

from molecule_scheduler_contract_admission import (
    assert_admission_stopped,
    assert_bounded_admission,
)
from molecule_scheduler_contract_cleanup import assert_cleanups, recorded_cleanups
from molecule_scheduler_contract_context import run_contract
from molecule_scheduler_contract_logs import assert_logs
from molecule_scheduler_contract_scripts import (
    CLEANUP_FAILURE,
    FAIL,
    FIRST_SIGNAL_STATUS,
    PASS,
    SECOND_SIGNAL_STATUS,
    SIGKILL,
    cleanup_specs,
    scenario_targets,
)
from molecule_scheduler_contract_statuses import assert_statuses, expected_exit_status
from molecule_scheduler_contract_telemetry import assert_telemetry
from molecule_scheduler_simulation import Simulation

__all__ = [
    "CLEANUP_FAILURE",
    "FAIL",
    "FIRST_SIGNAL_STATUS",
    "PASS",
    "SECOND_SIGNAL_STATUS",
    "SIGKILL",
    "assert_scheduler_invariants",
    "cleanup_specs",
    "recorded_cleanups",
    "scenario_targets",
]


def assert_scheduler_invariants(simulation: Simulation, status: int) -> None:
    """Assert every contract one scheduler run must satisfy.

    Parameters
    ----------
    simulation:
        Completed simulation whose recorded behaviour is checked.
    status:
        Exit status the scheduler returned.
    """
    contract = run_contract(simulation)
    assert_bounded_admission(contract)
    assert_admission_stopped(contract)
    assert_statuses(contract)
    assert_telemetry(contract)
    assert_cleanups(contract)
    assert_logs(contract)
    assert status == expected_exit_status(contract), (  # ruff: ignore[assert] - test helper assertion
        "the run must report its outcome"
    )
