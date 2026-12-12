"""Unit tests for the CodeGraph fixture's engine identity verification.

Two intermittent CI failures motivated these: a verifier that scanned procfs
twice and disagreed with itself, and a liveness outcome read back empty by
invocation ID. These are unit tests over scripted readings at the ``Readers``
and ``Timing`` seams, not behavioural tests; the behavioural boundary is in
``test_codegraph_fixture_behaviour.py``. A ``Probe`` value or exception in a
script is one reading; the last entry repeats.

Run with::

    uv run pytest tests/test_codegraph_fixture_observation.py
"""

from __future__ import annotations

import types

import pytest
from codegraph_fixture_world import (
    CODEGRAPH_UID,
    CONTROL_GROUP,
    ENGINE_PID,
    OTHER_PID,
    START_TICKS,
    Script,
    fake_timing,
    healthy_readers,
    load_scenario_module,
    unit_state,
)

Probe = load_scenario_module("codegraph_fixture_queries").Probe


@pytest.fixture(name="observation", scope="module")
def observation_fixture() -> types.ModuleType:
    """Return the verification module."""
    return load_scenario_module("codegraph_fixture_observation")


def _verify(observation: types.ModuleType, **overrides: object) -> int:
    """Verify one scripted engine on a fake clock.

    Returns
    -------
    int
        The verified PID.
    """
    return observation.verify_engine_owner(
        CODEGRAPH_UID,
        readers=healthy_readers(**overrides),
        timing=fake_timing().timing,
    )


def test_a_healthy_engine_is_verified_from_one_scan(
    observation: types.ModuleType,
) -> None:
    """Listener, uniqueness, cgroup and UID agreeing yields the MainPID."""
    verified = _verify(observation)

    assert verified == ENGINE_PID, f"verified {verified}, expected {ENGINE_PID}"


def test_a_start_that_becomes_visible_late_is_tolerated(
    observation: types.ModuleType,
) -> None:
    """MainPID without a start event, then with one, is a transition not a fault.

    The listener binds after systemd reports the PID, so the first readings are
    expected to be early.
    """
    verified = _verify(
        observation,
        has_start_event=Script(False, False, True),
        unit=Script(unit_state(None), unit_state()),
    )

    assert verified == ENGINE_PID, f"verified {verified}, expected {ENGINE_PID}"


def test_a_start_that_never_becomes_visible_times_out(
    observation: types.ModuleType,
) -> None:
    """A MainPID that never logs a listener start fails after a bounded wait."""
    with pytest.raises(RuntimeError, match="timed out waiting"):
        _verify(observation, has_start_event=Script(False))


def test_the_start_event_must_belong_to_the_current_main_pid(
    observation: types.ModuleType,
) -> None:
    """A start event for another PID does not establish identity."""
    with pytest.raises(RuntimeError, match="timed out waiting"):
        _verify(observation, has_start_event=lambda pid: pid == OTHER_PID)


def test_the_pid_that_vanishes_after_the_listener_is_a_failure(
    observation: types.ModuleType,
) -> None:
    """The reported CI failure: a MainPID that listened, then is not there.

    The old verifier scanned twice and raised ``found []``. With an identity
    established, an engine that is gone is a replaced or exited engine.
    """
    with pytest.raises(RuntimeError, match="replaced or exited"):
        _verify(
            observation,
            start_ticks=Script(START_TICKS, Probe.GONE),
            engine_pids=Script(set()),
        )


def test_a_recycled_pid_is_a_replacement(observation: types.ModuleType) -> None:
    """The same PID with a different start time is a different process."""
    with pytest.raises(RuntimeError, match="replaced or exited"):
        _verify(observation, start_ticks=Script(START_TICKS, START_TICKS + 5))


def test_a_replacement_at_the_trailing_check_is_a_failure(
    observation: types.ModuleType,
) -> None:
    """The identity can pass at the scan and change before the snapshot closes."""
    with pytest.raises(RuntimeError, match="replaced or exited"):
        _verify(
            observation,
            start_ticks=Script(START_TICKS, START_TICKS, START_TICKS + 9),
        )


def test_a_systemd_restart_before_the_scan_is_a_failure(
    observation: types.ModuleType,
) -> None:
    """A MainPID that changes under the identity must fail the verification."""
    with pytest.raises(RuntimeError, match="MainPID changed"):
        _verify(observation, unit=Script(unit_state(), unit_state(OTHER_PID)))


def test_a_systemd_restart_at_the_trailing_reading_is_a_failure(
    observation: types.ModuleType,
) -> None:
    """The MainPID can still change at the closing systemd reading."""
    with pytest.raises(RuntimeError, match="MainPID changed"):
        _verify(
            observation,
            unit=Script(unit_state(), unit_state(), unit_state(OTHER_PID)),
        )


def test_a_second_engine_is_a_failure(observation: types.ModuleType) -> None:
    """Another process running the engine binary fails immediately."""
    with pytest.raises(RuntimeError, match="expected only MainPID"):
        _verify(observation, engine_pids=Script({ENGINE_PID, OTHER_PID}))


def test_a_second_engine_is_a_failure_even_when_start_time_is_unreadable(
    observation: types.ModuleType,
) -> None:
    """A definite duplicate is not deferred because another reading failed.

    Retrying instead would let the duplicate exit before the next look, and
    the verifier would then pass a run that showed two engines.
    """
    with pytest.raises(RuntimeError, match="expected only MainPID"):
        _verify(
            observation,
            start_ticks=Script(START_TICKS, Probe.UNREADABLE, START_TICKS),
            engine_pids=Script({ENGINE_PID, OTHER_PID}, {ENGINE_PID}),
        )


def test_a_momentarily_unclassifiable_engine_is_retried(
    observation: types.ModuleType,
) -> None:
    """A scan that misses a still-present PID is looked at again."""
    scan = Script(set(), set(), {ENGINE_PID})

    verified = _verify(observation, engine_pids=scan)

    assert verified == ENGINE_PID, f"verified {verified}, expected {ENGINE_PID}"
    assert scan.calls == 3, "the scan must be repeated until the PID classifies"


def test_unreadable_procfs_is_retried_then_reported(
    observation: types.ModuleType,
) -> None:
    """A transient unreadable cgroup settles; a permanent one fails, bounded."""
    verified = _verify(observation, cgroup=Script(Probe.UNREADABLE, CONTROL_GROUP))
    assert verified == ENGINE_PID, f"verified {verified}, expected {ENGINE_PID}"

    with pytest.raises(RuntimeError, match="stayed unreadable"):
        _verify(observation, cgroup=Script(Probe.UNREADABLE))


def test_unreadable_uids_are_retried(observation: types.ModuleType) -> None:
    """An unreadable status file is a transient, not a UID verdict."""
    verified = _verify(
        observation,
        uids=Script(Probe.UNREADABLE, frozenset({CODEGRAPH_UID})),
    )

    assert verified == ENGINE_PID, f"verified {verified}, expected {ENGINE_PID}"


def test_unreadable_start_time_is_retried_before_identity(
    observation: types.ModuleType,
) -> None:
    """An unreadable stat while establishing identity is a start-up transition."""
    verified = _verify(observation, start_ticks=Script(Probe.UNREADABLE, START_TICKS))

    assert verified == ENGINE_PID, f"verified {verified}, expected {ENGINE_PID}"


def test_the_wrong_cgroup_is_a_failure(observation: types.ModuleType) -> None:
    """An engine outside the unit's cgroup fails without retrying."""
    with pytest.raises(RuntimeError, match="is outside"):
        _verify(observation, cgroup=Script("/user.slice/x"))


def test_the_wrong_uid_is_a_failure(observation: types.ModuleType) -> None:
    """Any UID other than the expected one fails."""
    with pytest.raises(RuntimeError, match="does not run as codegraph"):
        _verify(observation, uids=Script(frozenset({CODEGRAPH_UID, "0"})))


def test_the_expected_uid_is_a_parameter_not_a_lookup(
    observation: types.ModuleType,
) -> None:
    """The verifier compares to the UID it is given, so it needs no account."""
    verified = observation.verify_engine_owner(
        "4000",
        readers=healthy_readers(uids=Script(frozenset({"4000"}))),
        timing=fake_timing().timing,
    )

    assert verified == ENGINE_PID, f"verified {verified}, expected {ENGINE_PID}"
