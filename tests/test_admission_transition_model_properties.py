"""Model-only property and negative controls for the admission transition model.

The property composes transitions from a finite input space and checks that
intent never clears without a successful restart, retirement never happens
without healthy verification, and a retired legacy path is never recreated.
The negative controls prove each predicate can return false, so a green
property is not vacuous. Nothing here runs Ansible or touches a host.
"""

from __future__ import annotations

import dataclasses

import pytest
from admission_transition_model import (
    TASK_VERIFY_HEALTHY,
    BoundaryProbes,
    TransitionInput,
    TransitionObservation,
    TransitionState,
    step,
)
from hypothesis import given, settings
from hypothesis import strategies as st

REVISION_A = "a" * 40
REVISION_B = "b" * 40


def _intent_cleared_only_by_restart(
    before: TransitionState,
    after: TransitionState,
    observed: TransitionObservation,
    request: TransitionInput,
) -> bool:
    """Report whether required intent survived or cleared through a restart."""
    install_needed = (
        before.installed_revision != request.revision or not before.links_valid
    )
    render_changed = before.rendered_slots != request.slots
    intent_required = before.restart_pending or install_needed or render_changed
    if not intent_required or after.restart_pending:
        return True
    return observed.restart_attempts == 1 and observed.restart_succeeded


def _retired_only_after_healthy_verification(
    before: TransitionState,
    after: TransitionState,
    observed: TransitionObservation,
    request: TransitionInput,
) -> bool:
    """Report whether any retirement followed the requested healthy verification."""
    removed = (before.legacy_environment and not after.legacy_environment) or (
        before.legacy_source and not after.legacy_source
    )
    if not removed:
        return True
    return (
        request.verification == "healthy"
        and observed.verification_reached
        and not observed.run_failed
    )


def _retired_paths_are_never_recreated(
    before: TransitionState, after: TransitionState
) -> bool:
    """Report whether retirement remains final across one transition."""
    environment_recreated = not before.legacy_environment and after.legacy_environment
    source_recreated = not before.legacy_source and after.legacy_source
    return not environment_recreated and not source_recreated


def _observation_with(
    *,
    run_failed: bool,
    intent_after: bool,
    verification_reached: bool,
    restart_succeeded: bool = False,
) -> TransitionObservation:
    """Build a minimal observation for a negative control."""
    return TransitionObservation(
        run_failed=run_failed,
        failing_task=TASK_VERIFY_HEALTHY if run_failed else None,
        intent_after=intent_after,
        legacy_environment_after=False,
        legacy_source_after=True,
        installed_revision_after=REVISION_A,
        links_valid_after=True,
        rendered_slots_after=2,
        install_calls=0,
        restart_attempts=0,
        restart_succeeded=restart_succeeded,
        status_attempts=1,
        verification_reached=verification_reached,
        retirement_attempted=False,
        probes=BoundaryProbes(),
        service_operations=frozenset(),
        service_units=frozenset(),
    )


def test_intent_that_clears_without_a_restart_fails_its_invariant() -> None:
    """The invariant predicate rejects a cleared intent with no restart."""
    assert not _intent_cleared_only_by_restart(
        TransitionState(restart_pending=True),
        TransitionState(restart_pending=False),
        _observation_with(
            run_failed=False, intent_after=False, verification_reached=False
        ),
        TransitionInput(REVISION_A, 2, activate=True),
    ), "the invariant predicate must reject this control"


def test_intent_created_and_lost_within_a_transition_fails_its_invariant() -> None:
    """A change that sets and drops intent without a restart is rejected."""
    before = TransitionState(
        installed_revision=REVISION_A, links_valid=True, rendered_slots=2
    )
    request = TransitionInput(REVISION_B, 2, activate=False)
    after = TransitionState(
        installed_revision=REVISION_B,
        links_valid=True,
        rendered_slots=2,
        restart_pending=False,
    )
    observed = _observation_with(
        run_failed=False, intent_after=False, verification_reached=False
    )

    assert not _intent_cleared_only_by_restart(before, after, observed, request), (
        "a change that loses the intent it created must be rejected"
    )


def test_intent_that_clears_after_a_failed_restart_fails_its_invariant() -> None:
    """The predicate rejects a cleared intent whose only restart failed."""
    failed_restart = dataclasses.replace(
        _observation_with(
            run_failed=False, intent_after=False, verification_reached=False
        ),
        restart_attempts=1,
    )

    assert not _intent_cleared_only_by_restart(
        TransitionState(restart_pending=True),
        TransitionState(restart_pending=False),
        failed_restart,
        TransitionInput(REVISION_A, 2, activate=True),
    ), "a failed restart attempt must not clear the intent"


@pytest.mark.parametrize(
    ("observed", "message"),
    [
        pytest.param(
            _observation_with(
                run_failed=True, intent_after=False, verification_reached=True
            ),
            "a retirement on a failed run must be rejected",
            id="failed-run",
        ),
        pytest.param(
            _observation_with(
                run_failed=False, intent_after=False, verification_reached=False
            ),
            "a retirement that skipped verification must be rejected",
            id="no-verification",
        ),
    ],
)
def test_retirement_without_healthy_verification_fails_its_invariant(
    observed: TransitionObservation, message: str
) -> None:
    """The invariant predicate rejects a retirement without healthy verification."""
    assert not _retired_only_after_healthy_verification(
        TransitionState(),
        TransitionState(legacy_environment=False, legacy_source=True),
        observed,
        TransitionInput(REVISION_A, 2, activate=True),
    ), message


def test_an_unhealthy_request_cannot_retire_even_if_it_claims_success() -> None:
    """A retirement on an unhealthy request is rejected even with a success result."""
    before = TransitionState()
    after = TransitionState(legacy_environment=False, legacy_source=False)
    observed = _observation_with(
        run_failed=False, intent_after=False, verification_reached=True
    )
    request = TransitionInput(REVISION_A, 2, activate=True, verification="unhealthy")

    assert not _retired_only_after_healthy_verification(
        before, after, observed, request
    ), "an unhealthy request must not retire a legacy path"


@pytest.mark.parametrize(
    "after",
    [
        TransitionState(legacy_environment=True, legacy_source=False),
        TransitionState(legacy_environment=False, legacy_source=True),
    ],
    ids=["environment", "source"],
)
def test_a_recreated_legacy_path_fails_its_invariant(
    after: TransitionState,
) -> None:
    """The invariant predicate rejects either retired path coming back."""
    before = TransitionState(legacy_environment=False, legacy_source=False)

    assert not _retired_paths_are_never_recreated(before, after), (
        "the invariant predicate must reject this control"
    )


def _transition_strategy() -> st.SearchStrategy[TransitionInput]:
    """Return the finite generated transition input space."""
    return st.builds(
        TransitionInput,
        revision=st.sampled_from([REVISION_A, REVISION_B]),
        slots=st.sampled_from([2, 3]),
        activate=st.booleans(),
        install_fault=st.sampled_from(["none", "before_mutation", "after_receipt"]),
        restart_fault=st.booleans(),
        verification=st.sampled_from(["healthy", "unhealthy"]),
    )


@settings(max_examples=50, deadline=None, database=None)
@given(sequence=st.lists(_transition_strategy(), min_size=1, max_size=4))
def test_model_invariants_hold_over_generated_sequences(
    sequence: list[TransitionInput],
) -> None:
    """Every generated composition preserves the three central invariants."""
    state = TransitionState()
    for request in sequence:
        after, observed = step(state, request)
        assert _intent_cleared_only_by_restart(state, after, observed, request), (
            f"intent cleared without a successful restart: {state} -> {after}"
        )
        assert _retired_only_after_healthy_verification(
            state, after, observed, request
        ), f"legacy path retired without healthy verification: {state} -> {after}"
        assert _retired_paths_are_never_recreated(state, after), (
            f"a retired legacy path was recreated: {state} -> {after}"
        )
        state = after


@pytest.mark.parametrize(
    "transition",
    [
        TransitionInput(REVISION_A, 2, activate=False),
        TransitionInput(REVISION_B, 3, activate=False),
        TransitionInput(REVISION_A, 2, activate=True, install_fault="after_receipt"),
    ],
    ids=["deferred", "deferred-slot-change", "torn-install"],
)
def test_named_starting_requests_leave_intent_pending(
    transition: TransitionInput,
) -> None:
    """The named deferred and interrupted requests all retain intent."""
    _, observed = step(TransitionState(), transition)

    assert observed.intent_after, (
        "a run that changes or interrupts the package must retain intent"
    )
    assert observed.legacy_environment_after, (
        "expected observed.legacy_environment_after to hold"
    )
    assert observed.legacy_source_after, "expected observed.legacy_source_after to hold"
