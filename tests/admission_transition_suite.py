"""Bounded generated role-transition coverage for admission restart intent.

This module is deliberately not named ``test_*.py``. It runs real Ansible
roles and a bounded Hypothesis sample, so it is invoked explicitly by
``make test-admission-transitions`` rather than joining the default unit gate.
Its cheap model and wiring contracts stay in ``make test``.

Every explicit, generated and mutant case opens a fresh lifecycle: a fresh
root, managed home, command substitutes and supervisor process. The finite
sample is not exhaustive and is not a formal proof.

Run it with::

    make test-admission-transitions
"""

from __future__ import annotations

import typing as typ

import pytest
from admission_transition_cases import EXPLICIT_CASES, MUTANTS, MutantCase
from admission_transition_harness import transition_example
from admission_transition_mismatch import TransitionMismatchError
from admission_transition_model import TransitionInput, TransitionState, step
from admission_transition_oracle import assert_transition
from admission_transition_state import IsolationPreflightError
from admission_transition_trace import (
    TraceExample,
    append_trace,
    record_node,
    snapshot_summary,
)
from admission_transition_types import require
from hypothesis import given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from admission_transition_harness import TransitionSnapshot, _TransitionExample
    from admission_transition_model import TransitionObservation

__all__ = ["EXPLICIT_CASES", "MUTANTS", "REQUIRED_NODE_IDS"]

SUITE = "tests/admission_transition_suite.py"
REQUIRED_NODE_IDS = (
    SUITE + "::test_explicit_sequence[restart-failure-retry]",
    SUITE + "::test_explicit_sequence[interrupted-install-retry]",
    SUITE + "::test_explicit_sequence[deferred-unit-change]",
    SUITE + "::test_explicit_sequence[failed-verification-retry]",
    SUITE + "::test_generated_transitions",
    SUITE + "::test_mutant_rejected[late-install-intent]",
    SUITE + "::test_mutant_rejected[early-marker-clear]",
    SUITE + "::test_mutant_rejected[late-config-intent]",
    SUITE + "::test_mutant_rejected[retire-before-verify]",
    SUITE + "::test_mutant_rejected[retire-before-healthy-verify]",
    SUITE + "::test_mutant_rejected[suppressed-adoption-notify]",
    SUITE + "::test_isolation_preflight_rejects_a_missing_stub",
)


def _run_sequence(
    example: _TransitionExample, transitions: cabc.Sequence[TransitionInput]
) -> tuple[TransitionState, list[TransitionObservation], list[dict[str, object]]]:
    """Run named transitions through the model and the production role.

    Parameters
    ----------
    example
        Fresh lifecycle for one case.
    transitions
        Requested runs, in order.

    Returns
    -------
    tuple[TransitionState, list[TransitionObservation], list[dict[str, object]]]
        The final modelled state, each transition's observation, and each run's
        production snapshot summary.
    """
    state = TransitionState()
    observations: list[TransitionObservation] = []
    productions: list[dict[str, object]] = []
    for request in transitions:
        snapshot = example.run_transition(request)
        after, observed = step(state, request)
        assert_transition(observed, snapshot)
        observations.append(observed)
        productions.append(snapshot_summary(snapshot))
        state = after
    return state, observations, productions


@pytest.mark.parametrize("transitions", list(EXPLICIT_CASES))
def test_explicit_sequence(
    transitions: tuple[TransitionInput, ...], request: pytest.FixtureRequest
) -> None:
    """Every named sequence matches the model on fresh state.

    Parameters
    ----------
    transitions
        Requested runs, in order.
    request
        Pytest request used to read the case's readable id.
    """
    case = request.node.callspec.id
    with transition_example(case) as example:
        _, observations, productions = _run_sequence(example, transitions)
    append_trace(TraceExample("explicit", case, transitions, observations, productions))
    record_node(f"{SUITE}::test_explicit_sequence[{case}]")


def _transition_strategy() -> st.SearchStrategy[TransitionInput]:
    """Return the finite generated transition input space.

    Returns
    -------
    hypothesis.strategies.SearchStrategy[TransitionInput]
        Strategy over one transition request.
    """
    return st.builds(
        TransitionInput,
        revision=st.sampled_from(["a" * 40, "b" * 40]),
        slots=st.sampled_from([2, 3]),
        activate=st.booleans(),
        install_fault=st.sampled_from(["none", "before_mutation", "after_receipt"]),
        restart_fault=st.booleans(),
        verification=st.sampled_from(["healthy", "unhealthy"]),
    )


@settings(max_examples=3, derandomize=True, database=None, deadline=None)
@given(sequence=st.lists(_transition_strategy(), min_size=1, max_size=3))
def test_generated_transitions(sequence: list[TransitionInput]) -> None:
    """A bounded generated sample matches the model on fresh state.

    The property samples a finite space of at most three transitions over two
    revisions, two slot values, three install faults, a restart fault and two
    verification outcomes. It does not exhaust that space and is not a proof.

    Parameters
    ----------
    sequence
        One to three generated transition requests.
    """
    with transition_example("generated") as example:
        _, observations, productions = _run_sequence(example, sequence)
    append_trace(
        TraceExample("generated", "generated", sequence, observations, productions)
    )
    record_node(f"{SUITE}::test_generated_transitions")


def _drive_mutant(
    example: _TransitionExample,
    case: MutantCase,
    snapshots: list[TransitionSnapshot],
) -> None:
    """Run a mutant's transitions until the oracle rejects one."""
    state = TransitionState()
    for request in case.transitions:
        snapshot = example.run_transition(request)
        snapshots.append(snapshot)
        after, observed = step(state, request)
        assert_transition(observed, snapshot)
        state = after


@pytest.mark.parametrize("case", MUTANTS, ids=[case.name for case in MUTANTS])
def test_mutant_rejected(case: MutantCase) -> None:
    """Each anchored production mutation raises exactly its named mismatch.

    Parameters
    ----------
    case
        The mutant and its expected evidence.
    """
    snapshots: list[TransitionSnapshot] = []
    with (
        transition_example(case.name, mutation=case.mutation) as example,
        pytest.raises(TransitionMismatchError) as raised,
    ):
        _drive_mutant(example, case, snapshots)
    require(
        condition=raised.value.kind is case.expected,
        message=f"expected {case.expected}, observed {raised.value}",
    )
    case.evidence(snapshots)
    record_node(f"{SUITE}::test_mutant_rejected[{case.name}]")


def test_isolation_preflight_rejects_a_missing_stub() -> None:
    """The boundary must fail before any admission converge without its stub."""
    with (
        pytest.raises(IsolationPreflightError, match="systemctl substitute is absent"),
        transition_example("isolation", include_systemctl=False),
    ):
        pytest.fail("the isolation preflight must reject the absent stub")
    record_node(f"{SUITE}::test_isolation_preflight_rejects_a_missing_stub")
