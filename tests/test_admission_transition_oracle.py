"""Default-gate checks for the admission transition oracle's service accounting.

The real-role suite proves the oracle against production runs. These focused
cases prove the service-operation comparison in both directions without
starting Ansible: a matching snapshot passes, and an extra mutating operation
is rejected even when every expected operation is present.
"""

from __future__ import annotations

import dataclasses
import typing as typ

import pytest
from admission_transition_harness import TransitionSnapshot
from admission_transition_mismatch import MismatchKind, TransitionMismatchError
from admission_transition_model import (
    TASK_VERIFY_HEALTHY,
    TransitionInput,
    TransitionState,
    step,
)
from admission_transition_oracle import assert_transition
from admission_transition_oracle_events import (
    TASK_RETIRE,
    require_task_events,
    terminal_failed_task,
)
from admission_transition_state import HostState
from role_harness import SuccessfulRoleResult

if typ.TYPE_CHECKING:
    from admission_transition_model import TransitionObservation

REVISION_A = "a" * 40


def _event(kind: str, task: str) -> dict[str, object]:
    """Build a runner event naming one task."""
    return {"event": kind, "event_data": {"task": task}}


def _failed(task: str, *, ignored: bool = False) -> dict[str, object]:
    """Build a failed runner event, optionally ignored."""
    data: dict[str, object] = {"task": task}
    if ignored:
        data["ignore_errors"] = True
    return {"event": "runner_on_failed", "event_data": data}


def test_the_terminal_failure_is_the_last_unignored_failure() -> None:
    """A single terminal failure is selected."""
    events = [_failed(TASK_VERIFY_HEALTHY)]

    assert terminal_failed_task(events) == TASK_VERIFY_HEALTHY, (
        "the only failure must be the terminal one"
    )


def test_the_last_of_two_unignored_failures_is_terminal() -> None:
    """Two unignored failures select the later one."""
    events = [
        _failed("Install the pinned buildlimits package"),
        _failed("Restart the supervisor gracefully"),
    ]

    assert terminal_failed_task(events) == "Restart the supervisor gracefully", (
        "the later unignored failure must be terminal"
    )


def test_a_later_ignored_failure_does_not_replace_the_terminal_failure() -> None:
    """A later ignored health failure must not replace the terminal restart."""
    events = [
        _failed("Restart the supervisor gracefully"),
        _failed(TASK_VERIFY_HEALTHY, ignored=True),
    ]

    assert terminal_failed_task(events) == "Restart the supervisor gracefully", (
        "the ignored failure must not be treated as terminal"
    )


def _systemctl(arguments: list[str], **extra: object) -> dict[str, object]:
    """Build one `systemctl` substitute event."""
    return {"command": "systemctl", "argv": arguments, **extra}


def _host(
    *,
    marker: bool = False,
    legacy: bool = False,
    receipt: bool = False,
) -> HostState:
    """Build a host state, defaulting to the converged post-retirement shape.

    Parameters
    ----------
    marker
        Whether restart intent survived the run.
    legacy
        Whether both vendored legacy paths survived the run.
    receipt
        Whether the package receipt records the fixture revision.

    Returns
    -------
    HostState
        Host state with every link and slot already correct.
    """
    return HostState(
        marker=marker,
        legacy_environment=legacy,
        legacy_source=legacy,
        installed_revision=REVISION_A if receipt else None,
        links_valid=True,
        rendered_slots=2,
    )


def _snapshot(*extra: dict[str, object]) -> TransitionSnapshot:
    """Build a snapshot that matches one healthy activating transition."""
    return TransitionSnapshot(
        result=SuccessfulRoleResult(
            changed_count=0,
            ok_count=2,
            failed_count=0,
            argument_errors=(),
        ),
        events=(
            _event("runner_on_ok", "Restart the supervisor gracefully"),
            _event("runner_on_ok", TASK_VERIFY_HEALTHY),
            _event("runner_on_ok", TASK_RETIRE),
        ),
        uv_events=({"kind": "install", "marker_before": True},),
        systemctl_events=(
            _systemctl(["--user", "daemon-reload"]),
            _systemctl([
                "--user",
                "is-active",
                "buildlimits-supervisor.service",
            ]),
            _systemctl([
                "--user",
                "is-enabled",
                "buildlimits-sccache.service",
                "-l",
            ]),
            _systemctl([
                "--user",
                "show",
                "buildlimits-supervisor.service",
            ]),
            _systemctl([
                "--user",
                "enable",
                "buildlimits-sccache.service",
            ]),
            _systemctl([
                "--user",
                "enable",
                "buildlimits-supervisor.service",
            ]),
            _systemctl(
                [
                    "--user",
                    "restart",
                    "buildlimits-supervisor.service",
                ],
                marker=True,
                legacy_environment=True,
                legacy_source=True,
            ),
            *extra,
        ),
        status_events=({"command": "build-limits-status", "attempt": 1},),
        journal_events=(),
        config_write_marker=True,
        host=_host(receipt=True),
    )


def _observed() -> TransitionObservation:
    """Return the model's expectation for the matching transition."""
    _, observed = step(TransitionState(), TransitionInput(REVISION_A, 2, activate=True))
    return observed


def test_a_matching_snapshot_is_accepted() -> None:
    """The focused snapshot satisfies every oracle comparison."""
    assert_transition(_observed(), _snapshot())


def test_a_matching_deferred_snapshot_is_accepted() -> None:
    """A deferred transition with no manager call satisfies the comparison."""
    _, observed = step(
        TransitionState(), TransitionInput(REVISION_A, 2, activate=False)
    )

    assert_transition(observed, _deferred_snapshot())


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param(
            _systemctl(["--user", "enable", "buildlimits-sccache.service"]),
            id="duplicate-enable",
        ),
        pytest.param(
            _systemctl([
                "--user",
                "stop",
                "buildlimits-supervisor.service",
            ]),
            id="unexpected-stop",
        ),
    ],
)
def test_an_unexpected_mutating_operation_is_rejected(
    extra: dict[str, object],
) -> None:
    """A repeated or extra mutation fails even when every expected one ran."""
    with pytest.raises(TransitionMismatchError) as raised:
        assert_transition(_observed(), _snapshot(extra))

    assert raised.value.kind is MismatchKind.UNEXPECTED_SERVICE_OPERATION, (
        f"expected an unexpected-operation mismatch, observed {raised.value}"
    )


def test_an_enable_for_the_wrong_unit_is_rejected() -> None:
    """The sccache enable cannot be replaced by a second supervisor enable."""
    base = _snapshot()
    replaced = tuple(
        _systemctl(["--user", "enable", "buildlimits-supervisor.service"])
        if event.get("argv") == ["--user", "enable", "buildlimits-sccache.service"]
        else event
        for event in base.systemctl_events
    )
    wrong_unit = dataclasses.replace(base, systemctl_events=replaced)

    with pytest.raises(TransitionMismatchError) as raised:
        assert_transition(_observed(), wrong_unit)

    assert raised.value.kind is MismatchKind.MISSING_SERVICE_OPERATION, (
        f"expected a missing-operation mismatch, observed {raised.value}"
    )


def _unchanged_state() -> TransitionState:
    """Return a converged state with nothing for the next run to change."""
    return TransitionState(
        installed_revision=REVISION_A,
        links_valid=True,
        rendered_slots=2,
        restart_pending=False,
        legacy_environment=False,
        legacy_source=False,
        sccache_enabled=True,
        supervisor_enabled=True,
        supervisor_active=True,
    )


def _unchanged_snapshot(config_write_marker: bool | None) -> TransitionSnapshot:
    """Build a snapshot for a converged, non-activating run."""
    return TransitionSnapshot(
        result=SuccessfulRoleResult(
            changed_count=0, ok_count=0, failed_count=0, argument_errors=()
        ),
        events=(),
        uv_events=(),
        systemctl_events=(),
        status_events=(),
        journal_events=(),
        config_write_marker=config_write_marker,
        host=_host(receipt=True),
    )


def test_an_unexpected_config_write_is_rejected() -> None:
    """A configuration replacement the model does not expect fails."""
    _, observed = step(
        _unchanged_state(), TransitionInput(REVISION_A, 2, activate=False)
    )

    with pytest.raises(TransitionMismatchError) as raised:
        assert_transition(observed, _unchanged_snapshot(True))

    assert raised.value.kind is MismatchKind.UNEXPECTED_CONFIG_WRITE, (
        f"expected an unexpected-write mismatch, observed {raised.value}"
    )


def test_a_forbidden_retirement_attempt_is_rejected() -> None:
    """A failed, ignored retirement still counts as an attempted retirement."""
    _, deferred = step(
        TransitionState(), TransitionInput(REVISION_A, 2, activate=False)
    )
    snapshot = dataclasses.replace(
        _deferred_snapshot(), events=(_failed(TASK_RETIRE, ignored=True),)
    )

    with pytest.raises(TransitionMismatchError) as raised:
        require_task_events(deferred, snapshot)

    assert raised.value.kind is MismatchKind.UNEXPECTED_TASK_EVENT, (
        f"expected an unexpected-task mismatch, observed {raised.value}"
    )


def test_verification_before_restart_is_rejected() -> None:
    """Healthy verification before the restart fails the order check."""
    _, observed = step(TransitionState(), TransitionInput(REVISION_A, 2, activate=True))
    snapshot = dataclasses.replace(
        _snapshot(),
        events=(
            _event("runner_on_ok", TASK_VERIFY_HEALTHY),
            _event("runner_on_ok", "Restart the supervisor gracefully"),
            _event("runner_on_ok", TASK_RETIRE),
        ),
    )

    with pytest.raises(TransitionMismatchError) as raised:
        require_task_events(observed, snapshot)

    assert raised.value.kind is MismatchKind.VERIFICATION_BEFORE_RESTART, (
        f"expected a verification-order mismatch, observed {raised.value}"
    )


def _deferred_snapshot(*extra: dict[str, object]) -> TransitionSnapshot:
    """Build a snapshot matching one fresh deferred transition."""
    return TransitionSnapshot(
        result=SuccessfulRoleResult(
            changed_count=0, ok_count=1, failed_count=0, argument_errors=()
        ),
        events=(),
        uv_events=({"kind": "install", "marker_before": True},),
        systemctl_events=extra,
        status_events=(),
        journal_events=(),
        config_write_marker=True,
        host=_host(marker=True, legacy=True, receipt=True),
    )


def test_a_deferred_run_with_an_extra_reload_is_rejected() -> None:
    """A deferred transition must not invoke the user manager at all."""
    _, observed = step(
        TransitionState(), TransitionInput(REVISION_A, 2, activate=False)
    )

    with pytest.raises(TransitionMismatchError) as raised:
        assert_transition(
            observed, _deferred_snapshot(_systemctl(["--user", "daemon-reload"]))
        )

    assert raised.value.kind is MismatchKind.UNEXPECTED_SERVICE_OPERATION, (
        f"expected an unexpected-operation mismatch, observed {raised.value}"
    )
