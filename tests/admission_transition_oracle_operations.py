"""Judge the user-manager operations one production transition invoked.

The operation names are read from the substitute log, and unit-scoped mutations
are counted per unit so a repeated or wrong-unit operation cannot pass.
"""

from __future__ import annotations

import typing as typ

from admission_transition_mismatch import MismatchKind, fail
from admission_transition_state import event_argv

if typ.TYPE_CHECKING:
    from admission_transition_harness import TransitionSnapshot
    from admission_transition_model import TransitionObservation

MUTATING_OPERATIONS = frozenset({"disable", "enable", "restart", "start", "stop"})
OPERATIONS = frozenset({"daemon-reload", "is-active", "is-enabled", "show"})
OPERATIONS |= MUTATING_OPERATIONS


def mutation_counts(
    snapshot: TransitionSnapshot,
) -> dict[tuple[str, str], int]:
    """Count each mutating operation per unit.

    Parameters
    ----------
    snapshot
        The production run under comparison.

    Returns
    -------
    dict[tuple[str, str], int]
        Counts keyed by operation and unit.
    """
    counts: dict[tuple[str, str], int] = {}
    for event in snapshot.systemctl_events:
        arguments = event_argv(event)
        unit = next((token for token in arguments if token.endswith(".service")), "")
        for operation in MUTATING_OPERATIONS:
            if operation in arguments:
                key = (operation, unit)
                counts[key] = counts.get(key, 0) + 1
    return counts


def require_mutation_pairs(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require the expected unit-qualified mutations and no others.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    snapshot
        The production run under comparison.
    """
    counts = mutation_counts(snapshot)
    expected = observed_model.service_units
    missing = sorted(
        f"{operation} {unit or '<no unit>'}"
        for (operation, unit) in expected
        if counts.get((operation, unit), 0) < 1
    )
    if missing:
        fail(
            MismatchKind.MISSING_SERVICE_OPERATION,
            f"the run never invoked {missing}",
        )
    unexpected = sorted(
        f"{operation} {unit or '<no unit>'}"
        for (operation, unit) in counts
        if (operation, unit) not in expected
    )
    if unexpected:
        fail(
            MismatchKind.UNEXPECTED_SERVICE_OPERATION,
            f"the run invoked unexpected mutating operations {unexpected}",
        )
    duplicates = sorted(
        f"{operation} {unit or '<no unit>'} ({count})"
        for (operation, unit), count in counts.items()
        if count > 1
    )
    if duplicates:
        fail(
            MismatchKind.UNEXPECTED_SERVICE_OPERATION,
            f"the run repeated mutating operations {duplicates}",
        )


def operation_names(snapshot: TransitionSnapshot) -> set[str]:
    """Return the user-manager operations the run invoked.

    Parameters
    ----------
    snapshot
        The production run under comparison.

    Returns
    -------
    set[str]
        Recognised operation names.
    """
    return {
        operation
        for event in snapshot.systemctl_events
        for operation in OPERATIONS
        if operation in event_argv(event)
    }
