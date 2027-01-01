"""Default-gate table checks for the independent admission transition model.

Each case pins the model's reading of one rule with one transition and a known
starting state. The property and its negative controls live in
``tests/test_admission_transition_model_properties.py``.
"""

from __future__ import annotations

from admission_transition_model import (
    TASK_INSTALL,
    TASK_RESTART,
    TASK_VERIFY_HEALTHY,
    BoundaryProbes,
    TransitionInput,
    TransitionObservation,
    TransitionState,
    step,
)

REVISION_A = "a" * 40
REVISION_B = "b" * 40
DEFERRED = TransitionInput(revision=REVISION_A, slots=2, activate=False)


def _converged_state() -> TransitionState:
    """Return the state after one activating, healthy run."""
    state, _ = step(TransitionState(), TransitionInput(REVISION_A, 2, activate=True))
    return state


def _deferred_state() -> TransitionState:
    """Return the state after one deferred run with a pending restart."""
    state, _ = step(TransitionState(), DEFERRED)
    return state


def _assert_probes(observed: TransitionObservation, expected: BoundaryProbes) -> None:
    """Assert the run's boundary probes are exactly the expected ones."""
    assert observed.probes == expected, "the boundary probes must match"


def test_a_first_activating_run_installs_restarts_verifies_and_retires() -> None:
    """A fresh host needs one install, one restart, and one retirement."""
    state, observed = step(
        TransitionState(), TransitionInput(REVISION_A, 2, activate=True)
    )

    assert not observed.run_failed, "expected observed.run_failed to be false"
    assert observed.install_calls == 1, "expected observed.install_calls to equal 1"
    assert observed.restart_attempts == 1, (
        "expected observed.restart_attempts to equal 1"
    )
    assert observed.status_attempts == 1, "expected observed.status_attempts to equal 1"
    assert observed.verification_reached, (
        "expected observed.verification_reached to hold"
    )
    assert observed.retirement_attempted, (
        "expected observed.retirement_attempted to hold"
    )
    assert not observed.intent_after, "expected observed.intent_after to be false"
    assert not observed.legacy_environment_after, (
        "expected observed.legacy_environment_after to be false"
    )
    assert not observed.legacy_source_after, (
        "expected observed.legacy_source_after to be false"
    )
    assert observed.installed_revision_after == REVISION_A, (
        "expected observed.installed_revision_after to equal REVISION_A"
    )
    assert observed.links_valid_after, "expected observed.links_valid_after to hold"
    assert observed.rendered_slots_after == 2, (
        "expected observed.rendered_slots_after to equal 2"
    )
    assert observed.service_operations == frozenset({
        "daemon-reload",
        "enable",
        "is-active",
        "is-enabled",
        "restart",
        "show",
    }), "the modelled expectation must match"
    _assert_probes(
        observed,
        BoundaryProbes(
            marker_at_install=(True,),
            marker_at_config_write=True,
            marker_at_restart=(True,),
            legacy_at_restart=((True, True),),
        ),
    )
    assert observed.service_units == frozenset({
        ("enable", "buildlimits-sccache.service"),
        ("enable", "buildlimits-supervisor.service"),
        ("restart", "buildlimits-supervisor.service"),
    }), "the first run must enable both units and restart the supervisor"
    assert state == TransitionState(
        installed_revision=REVISION_A,
        links_valid=True,
        rendered_slots=2,
        restart_pending=False,
        legacy_environment=False,
        legacy_source=False,
        install_calls=1,
        built=frozenset({REVISION_A}),
        sccache_enabled=True,
        supervisor_enabled=True,
        supervisor_active=True,
    ), "the modelled expectation must match"


def test_a_deferred_run_keeps_intent_and_both_legacy_paths() -> None:
    """Deferring activation stops before every restart and retirement."""
    _, observed = step(TransitionState(), DEFERRED)

    assert not observed.run_failed, "expected observed.run_failed to be false"
    assert observed.install_calls == 1, "expected observed.install_calls to equal 1"
    assert observed.restart_attempts == 0, (
        "expected observed.restart_attempts to equal 0"
    )
    assert not observed.verification_reached, (
        "expected observed.verification_reached to be false"
    )
    assert not observed.retirement_attempted, (
        "expected observed.retirement_attempted to be false"
    )
    assert observed.intent_after, "expected observed.intent_after to hold"
    assert observed.legacy_environment_after, (
        "expected observed.legacy_environment_after to hold"
    )
    assert observed.legacy_source_after, "expected observed.legacy_source_after to hold"
    assert observed.service_operations == frozenset(), (
        "expected observed.service_operations to equal frozenset()"
    )
    _assert_probes(
        observed,
        BoundaryProbes(marker_at_install=(True,), marker_at_config_write=True),
    )


def test_a_changed_slot_records_intent_without_reinstalling() -> None:
    """A changed configuration owes a restart but not a new package."""
    _, observed = step(
        _converged_state(), TransitionInput(REVISION_A, 3, activate=False)
    )

    assert not observed.run_failed, "expected observed.run_failed to be false"
    assert observed.install_calls == 0, "expected observed.install_calls to equal 0"
    assert observed.restart_attempts == 0, (
        "expected observed.restart_attempts to equal 0"
    )
    assert observed.intent_after, "expected observed.intent_after to hold"
    assert observed.rendered_slots_after == 3, (
        "expected observed.rendered_slots_after to equal 3"
    )
    _assert_probes(observed, BoundaryProbes(marker_at_config_write=True))


def test_a_failed_restart_keeps_intent_and_blocks_everything_after_it() -> None:
    """A failed restart leaves intent, legacy paths and no verification."""
    _, observed = step(
        _deferred_state(),
        TransitionInput(REVISION_A, 2, activate=True, restart_fault=True),
    )

    assert observed.run_failed, "expected observed.run_failed to hold"
    assert observed.failing_task == TASK_RESTART, (
        "expected observed.failing_task to equal TASK_RESTART"
    )
    assert observed.restart_attempts == 1, (
        "expected observed.restart_attempts to equal 1"
    )
    assert not observed.verification_reached, (
        "expected observed.verification_reached to be false"
    )
    assert not observed.retirement_attempted, (
        "expected observed.retirement_attempted to be false"
    )
    assert observed.intent_after, "expected observed.intent_after to hold"
    assert observed.legacy_environment_after, (
        "expected observed.legacy_environment_after to hold"
    )
    assert observed.legacy_source_after, "expected observed.legacy_source_after to hold"
    assert observed.service_operations == frozenset({
        "daemon-reload",
        "is-active",
        "restart",
    }), "the failed restart must stop at the reload and restart"
    assert observed.service_units == frozenset({
        ("restart", "buildlimits-supervisor.service"),
    }), "a failed restart must not reach any enable or start"
    _assert_probes(
        observed,
        BoundaryProbes(
            marker_at_restart=(True,),
            legacy_at_restart=((True, True),),
        ),
    )


def test_a_successful_retry_clears_intent_and_retires() -> None:
    """A retry with nothing else to change reuses the install and restart."""
    failed, _ = step(
        _deferred_state(),
        TransitionInput(REVISION_A, 2, activate=True, restart_fault=True),
    )

    _, observed = step(failed, TransitionInput(REVISION_A, 2, activate=True))

    assert not observed.run_failed, "expected observed.run_failed to be false"
    assert observed.install_calls == 0, "expected observed.install_calls to equal 0"
    assert observed.restart_attempts == 1, (
        "expected observed.restart_attempts to equal 1"
    )
    assert not observed.intent_after, "expected observed.intent_after to be false"
    assert not observed.legacy_environment_after, (
        "expected observed.legacy_environment_after to be false"
    )
    assert not observed.legacy_source_after, (
        "expected observed.legacy_source_after to be false"
    )
    assert observed.verification_reached, (
        "expected observed.verification_reached to hold"
    )
    assert observed.retirement_attempted, (
        "expected observed.retirement_attempted to hold"
    )


def test_unhealthy_verification_keeps_legacy_after_the_marker_clears() -> None:
    """The restart clears intent, but only health permits retirement."""
    _, observed = step(
        _deferred_state(),
        TransitionInput(REVISION_A, 2, activate=True, verification="unhealthy"),
    )

    assert observed.run_failed, "expected observed.run_failed to hold"
    assert observed.failing_task == TASK_VERIFY_HEALTHY, (
        "expected observed.failing_task to equal TASK_VERIFY_HEALTHY"
    )
    assert observed.restart_attempts == 1, (
        "expected observed.restart_attempts to equal 1"
    )
    assert not observed.intent_after, "expected observed.intent_after to be false"
    assert observed.legacy_environment_after, (
        "expected observed.legacy_environment_after to hold"
    )
    assert observed.legacy_source_after, "expected observed.legacy_source_after to hold"
    assert observed.verification_reached, (
        "expected observed.verification_reached to hold"
    )
    assert not observed.retirement_attempted, (
        "expected observed.retirement_attempted to be false"
    )


def test_a_fault_before_mutation_leaves_the_receipt_unchanged() -> None:
    """Intent precedes a mutation that never happens."""
    _, observed = step(
        TransitionState(),
        TransitionInput(REVISION_A, 2, activate=True, install_fault="before_mutation"),
    )

    assert observed.run_failed, "expected observed.run_failed to hold"
    assert observed.failing_task == TASK_INSTALL, (
        "expected observed.failing_task to equal TASK_INSTALL"
    )
    assert observed.install_calls == 1, "expected observed.install_calls to equal 1"
    assert observed.installed_revision_after is None, (
        "expected observed.installed_revision_after to be absent"
    )
    assert not observed.links_valid_after, (
        "expected observed.links_valid_after to be false"
    )
    assert observed.rendered_slots_after is None, (
        "expected observed.rendered_slots_after to be absent"
    )
    assert observed.intent_after, "expected observed.intent_after to hold"
    assert not observed.verification_reached, (
        "expected observed.verification_reached to be false"
    )
    _assert_probes(observed, BoundaryProbes(marker_at_install=(True,)))
    assert observed.probes.marker_at_config_write is None, (
        "a fault before units must not claim a configuration probe"
    )


def test_a_fault_after_the_receipt_switches_nothing_until_the_next_run() -> None:
    """A torn build is beside the active release, so nothing points at it."""
    failed_state, failed = step(
        TransitionState(),
        TransitionInput(REVISION_A, 2, activate=True, install_fault="after_receipt"),
    )
    assert failed_state.install_calls == 1, "expected the torn install to count once"
    assert failed.run_failed, "expected failed.run_failed to hold"
    assert failed.failing_task == TASK_INSTALL, (
        "expected failed.failing_task to equal TASK_INSTALL"
    )
    assert failed.installed_revision_after is None, (
        "expected failed.installed_revision_after to be absent"
    )
    assert not failed.links_valid_after, "expected failed.links_valid_after to be false"
    assert failed.intent_after, "expected failed.intent_after to hold"
    assert not failed.verification_reached, (
        "expected failed.verification_reached to be false"
    )

    repaired_state, repaired = step(
        failed_state, TransitionInput(REVISION_A, 2, activate=True)
    )

    assert not repaired.run_failed, "expected repaired.run_failed to be false"
    assert repaired.install_calls == 1, "expected repaired.install_calls to equal 1"
    assert repaired.links_valid_after, "expected repaired.links_valid_after to hold"
    assert repaired.verification_reached, (
        "expected repaired.verification_reached to hold"
    )
    assert not repaired_state.restart_pending, (
        "expected repaired_state.restart_pending to be false"
    )
    assert repaired_state.install_calls == 2, (
        "expected the repair to add to the cumulative install count"
    )


def test_install_count_accumulates_across_runs() -> None:
    """The state's install count accumulates while each observation counts one run."""
    first, _ = step(TransitionState(), TransitionInput(REVISION_A, 2, activate=True))
    second, second_observed = step(first, TransitionInput(REVISION_B, 2, activate=True))

    assert first.install_calls == 1, "expected the first run to install once"
    assert second.install_calls == 2, (
        "expected the second revision to add to the cumulative count"
    )
    assert second_observed.install_calls == 1, (
        "expected the observation to count only its own run"
    )


def test_a_new_revision_owes_an_install_and_a_restart() -> None:
    """The receipt, not merely a valid link set, decides the install."""
    _, observed = step(
        _converged_state(), TransitionInput(REVISION_B, 2, activate=True)
    )

    assert not observed.run_failed, "expected observed.run_failed to be false"
    assert observed.install_calls == 1, "expected observed.install_calls to equal 1"
    assert observed.restart_attempts == 1, (
        "expected observed.restart_attempts to equal 1"
    )
    assert observed.installed_revision_after == REVISION_B, (
        "expected observed.installed_revision_after to equal REVISION_B"
    )
    assert observed.retirement_attempted, (
        "expected observed.retirement_attempted to hold"
    )


def test_an_invalid_link_repairs_without_changing_the_revision() -> None:
    """An invalid link set is enough to reinstall the same revision."""
    torn = TransitionState(
        installed_revision=REVISION_A,
        links_valid=False,
        rendered_slots=2,
        restart_pending=False,
        legacy_environment=False,
        legacy_source=False,
        install_calls=1,
    )

    _, observed = step(torn, TransitionInput(REVISION_A, 2, activate=True))

    assert not observed.run_failed, "expected observed.run_failed to be false"
    assert observed.install_calls == 1, "expected observed.install_calls to equal 1"
    assert observed.restart_attempts == 1, (
        "expected observed.restart_attempts to equal 1"
    )
    assert observed.links_valid_after, "expected observed.links_valid_after to hold"
