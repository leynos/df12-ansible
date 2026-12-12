"""Named disagreements between a production transition and the model.

Keeping the category and exception here lets every comparison module raise the
same typed failure without importing the comparison flow that aggregates them.
"""

from __future__ import annotations

import enum
import typing as typ


class MismatchKind(enum.StrEnum):
    """Stable names for the ways a production transition can disagree."""

    INCOMPLETE_RESULT = "incomplete_result"
    PRODUCTION_DRIFT = "production_drift"
    REJECTED_COMMAND = "rejected_command"
    INTENT_MISSING_AT_MUTATION = "intent_missing_at_mutation"
    INTENT_CLEARED_EARLY = "intent_cleared_early"
    INTENT_NOT_CLEARED = "intent_not_cleared"
    PREMATURE_RETIREMENT = "premature_retirement"
    MISSING_RETIREMENT = "missing_retirement"
    MISSING_INSTALL = "missing_install"
    UNEXPECTED_INSTALL = "unexpected_install"
    MISSING_RESTART = "missing_restart"
    UNEXPECTED_RESTART = "unexpected_restart"
    WRONG_REVISION = "wrong_revision"
    WRONG_LINKS = "wrong_links"
    WRONG_SLOTS = "wrong_slots"
    WRONG_STATUS_ATTEMPTS = "wrong_status_attempts"
    UNEXPECTED_OUTCOME = "unexpected_outcome"
    WRONG_FAILING_TASK = "wrong_failing_task"
    MARKER_AFTER_WRITE = "marker_after_write"
    UNEXPECTED_CONFIG_WRITE = "unexpected_config_write"
    VERIFICATION_BEFORE_RESTART = "verification_before_restart"
    MISSING_SERVICE_OPERATION = "missing_service_operation"
    UNEXPECTED_SERVICE_OPERATION = "unexpected_service_operation"
    MISSING_TASK_EVENT = "missing_task_event"
    UNEXPECTED_TASK_EVENT = "unexpected_task_event"


class TransitionMismatchError(AssertionError):
    """One production transition disagreed with the model.

    Parameters
    ----------
    kind
        Named mismatch category.
    message
        Human-readable evidence.
    """

    def __init__(self, kind: MismatchKind, message: str) -> None:
        """Initialize the named mismatch.

        Parameters
        ----------
        kind
            Named mismatch category.
        message
            Human-readable evidence.
        """
        super().__init__(f"{kind}: {message}")
        self.kind = kind


def fail(kind: MismatchKind, message: str) -> typ.NoReturn:
    """Raise a named transition mismatch.

    Parameters
    ----------
    kind
        Named mismatch category.
    message
        Human-readable evidence.

    Raises
    ------
    TransitionMismatchError
        Always.
    """
    raise TransitionMismatchError(kind, message)
