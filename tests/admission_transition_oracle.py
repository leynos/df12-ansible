"""Compare one production transition with the independent model.

Every comparison fails with a :class:`TransitionMismatchError` carrying a named
kind, so a mutant control can require exactly the mismatch its fault should
cause rather than accepting any failure. The checks are ordered from the most
specific evidence to the broadest: an incorrect marker at a package mutation is
reported before the final marker state it also changes.
"""

from __future__ import annotations

import typing as typ

from admission_transition_mismatch import MismatchKind, TransitionMismatchError, fail
from admission_transition_oracle_events import (
    require_no_rejections,
    require_task_events,
    terminal_failed_task,
)
from admission_transition_oracle_operations import (
    MUTATING_OPERATIONS,
    operation_names,
    require_mutation_pairs,
)
from admission_transition_production_tasks import require_production_tasks
from admission_transition_state import select_events
from role_harness import FailedRoleResult, RoleFailureKind

if typ.TYPE_CHECKING:
    from admission_transition_harness import TransitionSnapshot
    from admission_transition_model import TransitionObservation

__all__ = ["MismatchKind", "TransitionMismatchError", "assert_transition"]


def assert_transition(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require a production snapshot to match the model's observation.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    snapshot
        What the production run actually did.

    Raises
    ------
    TransitionMismatchError
        With the first named mismatch the evidence supports.
    """  # ruff: ignore[docstring-extraneous-exception] - a delegated check raises.
    _require_complete(snapshot)
    require_production_tasks()
    require_no_rejections(snapshot)
    install_events = select_events(snapshot.uv_events, kind="install")
    restart_events = select_events(snapshot.systemctl_events, argument="restart")
    _require_count(
        actual=len(install_events),
        expected=observed_model.install_calls,
        missing=MismatchKind.MISSING_INSTALL,
        extra=MismatchKind.UNEXPECTED_INSTALL,
    )
    _require_install_probes(observed_model, install_events)
    _require_count(
        actual=len(restart_events),
        expected=observed_model.restart_attempts,
        missing=MismatchKind.MISSING_RESTART,
        extra=MismatchKind.UNEXPECTED_RESTART,
    )
    _require_intent(observed_model, snapshot)
    _require_restart_probes(observed_model, restart_events)
    _require_legacy(observed_model, snapshot)
    _require_host_state(observed_model, snapshot)
    _require_status_attempts(observed_model, snapshot)
    _require_outcome(observed_model, snapshot)
    require_task_events(observed_model, snapshot)
    _require_service_operations(observed_model, snapshot)


def _require_complete(snapshot: TransitionSnapshot) -> None:
    """Reject a run whose runner result is incomplete.

    Parameters
    ----------
    snapshot
        The production run under comparison.
    """
    result = snapshot.result
    if isinstance(result, FailedRoleResult) and any(
        reason.kind is RoleFailureKind.INCOMPLETE_RESULT
        for reason in result.failure_reasons
    ):
        fail(
            MismatchKind.INCOMPLETE_RESULT,
            f"the role run produced no complete statistics: {result}",
        )


def _require_count(
    *, actual: int, expected: int, missing: MismatchKind, extra: MismatchKind
) -> None:
    """Require an observed invocation count to equal the modelled count.

    Parameters
    ----------
    actual
        Observed count.
    expected
        Modelled count.
    missing
        Mismatch kind when too few invocations happened.
    extra
        Mismatch kind when too many invocations happened.
    """
    if actual < expected:
        fail(missing, f"expected {expected} invocation(s), observed {actual}")
    if actual > expected:
        fail(extra, f"expected {expected} invocation(s), observed {actual}")


def _require_install_probes(
    observed_model: TransitionObservation,
    install_events: list[dict[str, object]],
) -> None:
    """Require intent to exist at every package mutation.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    install_events
        This run's install events.
    """
    actual = tuple(bool(event.get("marker_before")) for event in install_events)
    if actual != observed_model.probes.marker_at_install:
        fail(
            MismatchKind.INTENT_MISSING_AT_MUTATION,
            "marker presence at install invocations was "
            f"{actual}, expected {observed_model.probes.marker_at_install}",
        )


def _require_intent(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require the final restart intent to match the model.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    snapshot
        The production run under comparison.
    """
    if observed_model.intent_after and not snapshot.host.marker:
        fail(
            MismatchKind.INTENT_CLEARED_EARLY,
            "the marker was cleared but the model retains restart intent",
        )
    if not observed_model.intent_after and snapshot.host.marker:
        fail(
            MismatchKind.INTENT_NOT_CLEARED,
            "the marker survived but the model expects a restart to clear it",
        )


def _require_restart_probes(
    observed_model: TransitionObservation,
    restart_events: list[dict[str, object]],
) -> None:
    """Require intent and legacy paths to exist at each restart invocation.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    restart_events
        This run's restart events.
    """
    markers = tuple(bool(event.get("marker")) for event in restart_events)
    if markers != observed_model.probes.marker_at_restart:
        fail(
            MismatchKind.INTENT_CLEARED_EARLY,
            "marker presence at restart invocations was "
            f"{markers}, expected {observed_model.probes.marker_at_restart}",
        )
    legacy = tuple(
        (bool(event.get("legacy_environment")), bool(event.get("legacy_source")))
        for event in restart_events
    )
    if legacy != observed_model.probes.legacy_at_restart:
        fail(
            MismatchKind.PREMATURE_RETIREMENT,
            "legacy presence at restart invocations was "
            f"{legacy}, expected {observed_model.probes.legacy_at_restart}",
        )


def _require_legacy(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require both legacy paths' final presence to match the model.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    snapshot
        The production run under comparison.
    """
    host = snapshot.host
    for expected, observed, removal_failure, retention_failure, detail in (
        (
            observed_model.legacy_environment_after,
            host.legacy_environment,
            MismatchKind.PREMATURE_RETIREMENT,
            MismatchKind.MISSING_RETIREMENT,
            "the vendored tool environment",
        ),
        (
            observed_model.legacy_source_after,
            host.legacy_source,
            MismatchKind.PREMATURE_RETIREMENT,
            MismatchKind.MISSING_RETIREMENT,
            "the vendored source directory",
        ),
    ):
        if expected and not observed:
            fail(
                removal_failure,
                f"{detail} was removed before the model permits retirement",
            )
        if not expected and observed:
            fail(
                retention_failure,
                f"{detail} survived a retirement the model expects",
            )


def _require_host_state(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require receipt, link and render state to match the model.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    snapshot
        The production run under comparison.
    """
    host = snapshot.host
    if host.installed_revision != observed_model.installed_revision_after:
        fail(
            MismatchKind.WRONG_REVISION,
            f"receipt revision was {host.installed_revision!r}, expected "
            f"{observed_model.installed_revision_after!r}",
        )
    if host.links_valid != observed_model.links_valid_after:
        fail(
            MismatchKind.WRONG_LINKS,
            f"link validity was {host.links_valid}, expected "
            f"{observed_model.links_valid_after}",
        )
    if host.rendered_slots != observed_model.rendered_slots_after:
        fail(
            MismatchKind.WRONG_SLOTS,
            f"rendered slots were {host.rendered_slots!r}, expected "
            f"{observed_model.rendered_slots_after!r}",
        )


def _require_status_attempts(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require the status-query count to match the model.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    snapshot
        The production run under comparison.
    """
    if len(snapshot.status_events) != observed_model.status_attempts:
        fail(
            MismatchKind.WRONG_STATUS_ATTEMPTS,
            f"observed {len(snapshot.status_events)} status attempt(s), expected "
            f"{observed_model.status_attempts}",
        )


def _require_outcome(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require the run outcome and failing task to match the model.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    snapshot
        The production run under comparison.
    """
    succeeded = snapshot.result.is_successful()
    if succeeded == observed_model.run_failed:
        fail(
            MismatchKind.UNEXPECTED_OUTCOME,
            f"run success was {succeeded}, expected failure "
            f"{observed_model.run_failed}",
        )
    terminal = terminal_failed_task(snapshot.events)
    if observed_model.run_failed:
        if observed_model.failing_task != terminal:
            fail(
                MismatchKind.WRONG_FAILING_TASK,
                f"the terminal failure was {terminal!r}, expected "
                f"{observed_model.failing_task!r}",
            )
    elif terminal is not None:
        fail(
            MismatchKind.UNEXPECTED_OUTCOME,
            f"a successful run ended with failed task {terminal!r}",
        )


def _require_service_operations(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require every expected user-manager operation to appear.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    snapshot
        The production run under comparison.
    """
    seen = operation_names(snapshot)
    missing = sorted(observed_model.service_operations - seen)
    if missing:
        fail(
            MismatchKind.MISSING_SERVICE_OPERATION,
            f"the run never invoked {missing}",
        )
    # Read-only probes may legitimately vary, but a manager mutation the model
    # does not expect is always wrong. `daemon-reload` has no unit, so it is
    # checked here rather than through the unit-qualified counts.
    unexpected_operations = sorted(
        (seen & (MUTATING_OPERATIONS | {"daemon-reload"}))
        - observed_model.service_operations
    )
    if unexpected_operations:
        fail(
            MismatchKind.UNEXPECTED_SERVICE_OPERATION,
            f"the run invoked unexpected operations {unexpected_operations}",
        )
    require_mutation_pairs(observed_model, snapshot)
