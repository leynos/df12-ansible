"""Script the private targets and cleanup behaviour one simulated run uses.

The example tests and the generated property test describe the same scheduler,
so they share one vocabulary of terminal statuses and one way of naming the
private targets a run schedules. The signal constants name the signals an
operator can deliver, and the status constants name what each scenario reports
afterwards, so both test modules describe the same run.

Only the scripted inputs live here. What a run records is read through
:class:`~molecule_scheduler_contract_context.RunContract` and checked by the
module that owns each contract.
"""

import collections.abc as cabc

from molecule_scenario_policy import scenario_cleanup_target
from molecule_scheduler_fakes import CleanupSpec

PASS = "PASS"  # ruff: ignore[hardcoded-password-string] - display status, not a credential.
FAIL = "FAIL"
CANCEL = "CANCEL"
SKIP = "SKIP"
CLEANUP_FAILURE = "CLEANUP-FAIL"
ADMITTED_STATUSES = frozenset({PASS, FAIL, CANCEL, CLEANUP_FAILURE})
UNADMITTED_STATUSES = frozenset({SKIP, CANCEL})
CLEANUP_STATUSES = frozenset({FAIL, CANCEL, CLEANUP_FAILURE})
SIGTERM = 15
SIGINT = 2
SIGKILL = 9
FIRST_SIGNAL_STATUS = 128 + SIGTERM
SECOND_SIGNAL_STATUS = 128 + SIGINT


def scenario_targets(count: int) -> tuple[str, ...]:
    """Return *count* private scenario targets in scheduled order.

    Returns
    -------
    tuple[str, ...]
        Targets that each have a matching cleanup target.
    """
    return tuple(f"molecule-scenario-{letter}" for letter in "abcdefgh"[:count])


def cleanup_specs(
    targets: cabc.Sequence[str],
    *,
    exit_code: int = 0,
    timeouts: bool = False,
) -> dict[str, CleanupSpec]:
    """Return a cleanup script for every scheduled *target*.

    Returns
    -------
    dict[str, CleanupSpec]
        Cleanup behaviour keyed by cleanup target.
    """
    return {
        scenario_cleanup_target(target): CleanupSpec(
            exit_code=exit_code, timeouts=timeouts
        )
        for target in targets
    }
