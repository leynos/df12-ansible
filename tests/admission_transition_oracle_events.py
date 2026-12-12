"""Read and judge the Ansible Runner events of one production transition."""

from __future__ import annotations

import typing as typ

from admission_transition_mismatch import MismatchKind, fail
from admission_transition_model import TASK_RESTART, TASK_VERIFY_HEALTHY

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from admission_transition_harness import TransitionSnapshot
    from admission_transition_model import TransitionObservation

TASK_MARKER_WRITE = "Write the restart marker"
TASK_CONFIG_WRITE = "Write the supervisor configuration"
TASK_CLEAR_MARKER = "Clear the pending-restart marker"
TASK_RETIRE = "Remove the retired vendored-package paths"
TASK_ADOPTION_REQUIRE = (
    "Require a supervisor that was restarted onto the installed package"
)


def require_no_rejections(snapshot: TransitionSnapshot) -> None:
    """Reject any substitute invocation the boundary did not recognise.

    Parameters
    ----------
    snapshot
        The production run under comparison.
    """
    rejected = [
        event
        for event in (
            *snapshot.uv_events,
            *snapshot.systemctl_events,
            *snapshot.status_events,
            *snapshot.journal_events,
        )
        if event.get("rejected") or event.get("kind") == "rejected"
    ]
    if rejected:
        fail(
            MismatchKind.REJECTED_COMMAND,
            f"the substitutes rejected {rejected!r}",
        )


def require_task_events(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require the marker, clear and retirement task orderings.

    Parameters
    ----------
    observed_model
        What the model says the transition must do.
    snapshot
        The production run under comparison.
    """
    ok_names = succeeded_task_names(snapshot)
    changed = succeeded_task_names(snapshot, changed_only=True)
    _require_marker_before_config(observed_model, changed, snapshot)
    _require_clear_after_restart(ok_names, snapshot)
    _require_verification_after_restart(observed_model, snapshot)
    _require_retirement_order(observed_model, ok_names, snapshot)
    _require_retirement_presence(observed_model, ok_names, snapshot)


def _require_marker_before_config(
    observed_model: TransitionObservation,
    changed: set[str],
    snapshot: TransitionSnapshot,
) -> None:
    """Require the marker to exist when a configuration replacement happens."""
    expected = observed_model.probes.marker_at_config_write
    observed = snapshot.config_write_marker
    if observed is False:
        fail(
            MismatchKind.INTENT_MISSING_AT_MUTATION,
            "the marker was absent when the configuration was replaced",
        )
    if expected is None and observed is True:
        fail(
            MismatchKind.UNEXPECTED_CONFIG_WRITE,
            "the configuration was replaced although the model expects no change",
        )
    if expected is not None and observed is not True:
        fail(
            MismatchKind.INTENT_MISSING_AT_MUTATION,
            "the configuration write has no marker observation",
        )
    if TASK_CONFIG_WRITE in changed:
        _require_marker_precedes_config(snapshot)


def _require_marker_precedes_config(snapshot: TransitionSnapshot) -> None:
    """Require the restart marker to be written before the configuration."""
    marker_indexes = event_indexes(snapshot, "runner_on_ok", TASK_MARKER_WRITE)
    config_indexes = event_indexes(snapshot, "runner_on_ok", TASK_CONFIG_WRITE)
    if not marker_indexes or min(marker_indexes) > min(config_indexes):
        fail(
            MismatchKind.MARKER_AFTER_WRITE,
            "the configuration was replaced before the restart marker",
        )


def _require_clear_after_restart(
    ok_names: set[str], snapshot: TransitionSnapshot
) -> None:
    """Require a marker clear to follow the successful restart."""
    if TASK_CLEAR_MARKER not in ok_names:
        return
    clear = event_indexes(snapshot, "runner_on_ok", TASK_CLEAR_MARKER)
    restart = event_indexes(snapshot, "runner_on_ok", TASK_RESTART)
    if not restart or min(clear) < min(restart):
        fail(
            MismatchKind.INTENT_CLEARED_EARLY,
            "the marker was cleared before the restart handler succeeded",
        )


def _require_retirement_order(
    observed_model: TransitionObservation,
    ok_names: set[str],
    snapshot: TransitionSnapshot,
) -> None:
    """Require retirement to follow a successful health verification."""
    if TASK_RETIRE not in ok_names or not observed_model.retirement_attempted:
        return
    retire = event_indexes(snapshot, "runner_on_ok", TASK_RETIRE)
    verify = event_indexes(snapshot, "runner_on_ok", TASK_VERIFY_HEALTHY)
    if not verify or min(retire) < min(verify):
        fail(
            MismatchKind.PREMATURE_RETIREMENT,
            "retirement ran before health verification succeeded",
        )


def _require_verification_after_restart(
    observed_model: TransitionObservation, snapshot: TransitionSnapshot
) -> None:
    """Require healthy verification to follow a successful restart."""
    if not (observed_model.restart_succeeded and observed_model.retirement_attempted):
        return
    restart = event_indexes(snapshot, "runner_on_ok", TASK_RESTART)
    verify = event_indexes(snapshot, "runner_on_ok", TASK_VERIFY_HEALTHY)
    if not restart or not verify:
        fail(
            MismatchKind.VERIFICATION_BEFORE_RESTART,
            "the restart or its health verification has no event",
        )
    if min(verify) < min(restart):
        fail(
            MismatchKind.VERIFICATION_BEFORE_RESTART,
            "health verification did not follow the successful restart",
        )


def _require_retirement_presence(
    observed_model: TransitionObservation,
    ok_names: set[str],
    snapshot: TransitionSnapshot,
) -> None:
    """Require retirement exactly when the model expects it."""
    retired = TASK_RETIRE in ok_names
    if observed_model.retirement_attempted and not retired:
        fail(
            MismatchKind.MISSING_TASK_EVENT,
            "the retirement task did not succeed",
        )
    if not observed_model.retirement_attempted and _retirement_attempted(snapshot):
        fail(
            MismatchKind.UNEXPECTED_TASK_EVENT,
            "the retirement task ran on a transition the model forbids it",
        )


def _retirement_attempted(snapshot: TransitionSnapshot) -> bool:
    """Report whether the retirement task ran to success or failure.

    Returns
    -------
    bool
        ``True`` when the retirement task reported ok or failed.
    """
    return any(
        event_task(event) == TASK_RETIRE
        and event.get("event") in {"runner_on_ok", "runner_on_failed"}
        for event in snapshot.events
    )


def event_task(event: dict[str, object]) -> str:
    """Read a runner event's task name.

    Parameters
    ----------
    event
        One Ansible Runner event.

    Returns
    -------
    str
        The task name, or an empty string.
    """
    data = event.get("event_data")
    if isinstance(data, dict):
        task = data.get("task")
        if isinstance(task, str):
            return task
    return ""


def terminal_failed_task(events: cabc.Iterable[dict[str, object]]) -> str | None:
    """Return the task whose unignored failure ended the run.

    Parameters
    ----------
    events
        Ansible Runner events in order.

    Returns
    -------
    str | None
        The last unignored failed task name, or ``None``.
    """
    failed = [
        event
        for event in events
        if event.get("event") == "runner_on_failed" and not _failure_ignored(event)
    ]
    return event_task(failed[-1]) if failed else None


def _failure_ignored(event: dict[str, object]) -> bool:
    """Report whether a failure event was ignored.

    Returns
    -------
    bool
        ``True`` when the event reports ``ignore_errors``.
    """
    data = event.get("event_data")
    return isinstance(data, dict) and data.get("ignore_errors") is True


def failed_task_names(snapshot: TransitionSnapshot) -> list[str]:
    """Return failed task names in event order.

    Parameters
    ----------
    snapshot
        The production run under comparison.

    Returns
    -------
    list[str]
        Failed task names.
    """
    return [
        event_task(event)
        for event in snapshot.events
        if event.get("event") == "runner_on_failed"
    ]


def succeeded_task_names(
    snapshot: TransitionSnapshot, *, changed_only: bool = False
) -> set[str]:
    """Return every task that reported a successful result.

    Parameters
    ----------
    snapshot
        The production run under comparison.
    changed_only
        Restrict the result to tasks that also reported a change.

    Returns
    -------
    set[str]
        Successful, and optionally changed, task names.
    """
    return {
        event_task(event)
        for event in snapshot.events
        if event.get("event") == "runner_on_ok"
        and (event_changed(event) if changed_only else True)
    }


def event_changed(event: dict[str, object]) -> bool:
    """Report whether an ok event's result reports a change.

    Parameters
    ----------
    event
        One Ansible Runner event.

    Returns
    -------
    bool
        ``True`` when the result's ``changed`` field is exactly true.
    """
    data = event.get("event_data")
    if not isinstance(data, dict):
        return False
    result = data.get("res")
    return isinstance(result, dict) and result.get("changed") is True


def event_indexes(snapshot: TransitionSnapshot, kind: str, task: str) -> list[int]:
    """Return indexes of events of *kind* for *task*.

    Parameters
    ----------
    snapshot
        The production run under comparison.
    kind
        Ansible Runner event name.
    task
        Task name to select.

    Returns
    -------
    list[int]
        Event indexes in order.
    """
    return [
        index
        for index, event in enumerate(snapshot.events)
        if event.get("event") == kind and event_task(event) == task
    ]
