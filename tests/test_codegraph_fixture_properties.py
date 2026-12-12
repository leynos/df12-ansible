"""Property tests for the CodeGraph fixture's observation invariants.

The scripted scenario tests stay as readable regression cases; these state the
invariants over generated inputs. The engine verifier may return a PID only
when one identity holds across every reading and exactly one engine exists.
The liveness reader's invariants live in
``test_codegraph_fixture_liveness_properties.py``.

Run with::

    uv run pytest tests/test_codegraph_fixture_properties.py
"""

from __future__ import annotations

import collections.abc as cabc
import typing as typ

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
from hypothesis import given, settings
from hypothesis import strategies as st

OBSERVATION = load_scenario_module("codegraph_fixture_observation")
QUERIES = load_scenario_module("codegraph_fixture_queries")
Probe = QUERIES.Probe

FAULTS = (
    "none",
    "replaced_at_scan",
    "replaced_at_trailing",
    "gone",
    "main_pid_changed_before",
    "main_pid_changed_after",
    "duplicate",
    "wrong_cgroup",
    "wrong_uid",
)


def _counting(by_call: cabc.Callable[[int], object]) -> cabc.Callable[..., object]:
    """Build a reader whose answer depends on how many times it was called.

    Returns
    -------
    collections.abc.Callable
        The reader.
    """
    calls = {"n": 0}

    def read(*_args: object) -> object:
        """Answer the next reading."""
        calls["n"] += 1
        return by_call(calls["n"])

    return read


def _faulty_readers(fault: str, late_start: int, unreadable: int) -> object:
    """Build readers carrying one fault plus bounded transient noise.

    Returns
    -------
    object
        A ``Readers``.
    """
    return healthy_readers(
        has_start_event=_counting(lambda n: n > late_start),
        start_ticks=_counting(
            lambda n: {
                "replaced_at_scan": START_TICKS + (n > 1),
                "replaced_at_trailing": START_TICKS + (n > 2),
                "gone": Probe.GONE if n > 1 else START_TICKS,
            }.get(fault, START_TICKS)
        ),
        unit=_counting(
            lambda n: unit_state(
                OTHER_PID
                if (fault == "main_pid_changed_before" and n > 1)
                or (fault == "main_pid_changed_after" and n > 2)
                else ENGINE_PID
            )
        ),
        engine_pids=Script(
            {ENGINE_PID, OTHER_PID} if fault == "duplicate" else {ENGINE_PID}
        ),
        cgroup=_counting(
            lambda n: (
                Probe.UNREADABLE
                if n <= unreadable
                else ("/user.slice/x" if fault == "wrong_cgroup" else CONTROL_GROUP)
            )
        ),
        uids=Script(
            frozenset({CODEGRAPH_UID, "0"})
            if fault == "wrong_uid"
            else frozenset({CODEGRAPH_UID})
        ),
    )


@settings(max_examples=150, deadline=None)
@given(
    fault=st.sampled_from(FAULTS),
    late_start=st.integers(min_value=0, max_value=20),
    unreadable=st.integers(min_value=0, max_value=10),
)
def test_a_pid_is_returned_only_when_one_identity_holds(
    fault: str, late_start: int, unreadable: int
) -> None:
    """Bounded transients never fail a healthy engine; any real fault always does."""
    readers = _faulty_readers(fault, late_start, unreadable)
    timing = fake_timing().timing

    if fault == "none":
        verified = OBSERVATION.verify_engine_owner(
            CODEGRAPH_UID, readers=readers, timing=timing
        )
        assert verified == ENGINE_PID, f"healthy engine verified as {verified}"
    else:
        with pytest.raises(RuntimeError):
            OBSERVATION.verify_engine_owner(
                CODEGRAPH_UID, readers=readers, timing=timing
            )


def _is_healthy(snapshot: typ.Any) -> bool:  # ruff: ignore[any-type] - a dynamically loaded dataclass.
    """State the invariant independently of ``judge``.

    Returns
    -------
    bool
        Whether every reading describes the one expected engine.
    """
    return (
        snapshot.ticks_before == START_TICKS
        and snapshot.ticks_after == START_TICKS
        and snapshot.main_pid_before == ENGINE_PID
        and snapshot.main_pid_after == ENGINE_PID
        and snapshot.engines == {ENGINE_PID}
        and snapshot.cgroup == CONTROL_GROUP
        and snapshot.uids == {CODEGRAPH_UID}
    )


_ticks = st.sampled_from([START_TICKS, START_TICKS + 1, Probe.GONE, Probe.UNREADABLE])
_main_pids = st.sampled_from([ENGINE_PID, OTHER_PID, None])
_engines = st.sampled_from([
    frozenset(),
    frozenset({ENGINE_PID}),
    frozenset({OTHER_PID}),
    frozenset({ENGINE_PID, OTHER_PID}),
])
_cgroups = st.sampled_from([CONTROL_GROUP, "/user.slice/x", Probe.UNREADABLE])
_uids = st.sampled_from([
    frozenset({CODEGRAPH_UID}),
    frozenset({CODEGRAPH_UID, "0"}),
    frozenset({"0"}),
    Probe.UNREADABLE,
])


@settings(max_examples=400, deadline=None)
@given(
    snapshot=st.builds(
        QUERIES.Snapshot,
        ticks_before=_ticks,
        main_pid_before=_main_pids,
        engines=_engines,
        cgroup=_cgroups,
        uids=_uids,
        ticks_after=_ticks,
        main_pid_after=_main_pids,
    )
)
def test_a_snapshot_is_settled_healthy_exactly_when_every_reading_agrees(
    snapshot: object,
) -> None:
    """``judge`` says True only for the fully consistent snapshot, never otherwise."""
    identity = QUERIES.EngineIdentity(ENGINE_PID, START_TICKS)

    try:
        settled = OBSERVATION.judge(
            identity, snapshot, control_group=CONTROL_GROUP, expected_uid=CODEGRAPH_UID
        )
    except RuntimeError:
        settled = False

    assert settled == _is_healthy(snapshot), f"verdict {settled} for {snapshot!r}"
