"""Properties of the volume policy over generated volumes and transitions."""

from __future__ import annotations

import contextlib
import dataclasses as dc
import typing as typ

import pytest
from ansible_collections.df12.scaleway.plugins.module_utils import block_storage
from ansible_collections.df12.scaleway.tests.unit.plugins.module_utils.fake_volumes import (
    DETACHED,
    REQUEST,
    FakeClock,
    FakeStore,
)
from hypothesis import given
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from ansible_collections.df12.scaleway.tests.unit.plugins.module_utils.fake_volumes import (
        Reading,
    )

STATUSES = st.sampled_from([
    "creating",
    "available",
    "updating",
    "in_use",
    "snapshotting",
    "error",
])
ATTACHMENTS = st.sampled_from(["attaching", "attached", "detaching", "error"])
READINGS = st.lists(
    st.tuples(STATUSES, st.none() | ATTACHMENTS), min_size=1, max_size=20
)
VOLUMES = st.builds(
    block_storage.Volume,
    identifier=st.uuids().map(str),
    name=st.just(REQUEST.name),
    size_gb=st.just(REQUEST.size_gb) | st.floats(1, 100),
    status=STATUSES,
    owners=st.dictionaries(st.sampled_from(["server-1", "server-2"]), ATTACHMENTS),
)
GOALS = st.builds(
    block_storage.Goal,
    server_id=st.just(REQUEST.server_id),
    state=st.sampled_from([block_storage.AVAILABLE, block_storage.ATTACHED]),
)
TIMEOUTS = st.integers(min_value=0, max_value=30)


@given(readings=READINGS, goal=GOALS, timeout=TIMEOUTS)
def test_wait_returns_only_the_goal_and_keeps_to_the_timeout(
    readings: list[Reading], goal: block_storage.Goal, timeout: int
) -> None:
    """A wait ends with the wanted state or an error, and never overruns."""
    clock = FakeClock()
    store = FakeStore(DETACHED, readings=readings)
    failure = ""
    volume = None
    try:
        volume = block_storage.wait_for_state(
            store, DETACHED, goal, clock.limit(timeout)
        )
    except block_storage.BlockStorageError as error:
        failure = str(error)
    waited = sum(clock.sleeps)
    assert waited <= timeout, clock.sleeps
    if volume is not None:
        assert block_storage.state_for(volume, REQUEST.server_id) == goal.state, volume
    elif "error status" not in failure:
        assert f"after {timeout} seconds" in failure, failure
        assert waited == timeout, "a wait must not give up early"


@given(status=STATUSES, attachment=st.none() | ATTACHMENTS)
def test_attached_means_that_both_statuses_agree(
    status: str, attachment: str | None
) -> None:
    """Neither the volume nor its attachment proves readiness alone."""
    owners = {} if attachment is None else {REQUEST.server_id: attachment}
    volume = dc.replace(DETACHED, status=status, owners=owners)
    is_attached = block_storage.state_for(volume, REQUEST.server_id) == "attached"
    assert is_attached == ((status, attachment) == ("in_use", "attached")), volume


@given(volumes=st.lists(VOLUMES, max_size=3))
def test_only_a_suitable_volume_is_accepted(
    volumes: list[block_storage.Volume],
) -> None:
    """A single healthy volume of the right size and owner is the only match."""
    is_suitable = len(volumes) == 1 and all(
        volume.size_gb == REQUEST.size_gb
        and "server-2" not in volume.owners
        and "error" not in {volume.status, *volume.owners.values()}
        for volume in volumes
    )
    if is_suitable or not volumes:
        expected = volumes[0] if volumes else None
        assert block_storage.require_suitable(volumes, REQUEST) == expected, volumes
        return
    store = FakeStore(*volumes)
    with pytest.raises(block_storage.BlockStorageError):
        block_storage.provide_volume(
            store, REQUEST, FakeClock().limit(0), check_mode=False
        )
    assert not store.changes, "a refusal must not follow a change"


@given(volumes=st.lists(VOLUMES, max_size=3))
def test_check_mode_never_changes_anything(
    volumes: list[block_storage.Volume],
) -> None:
    """Check mode sends no change and never waits, whatever exists."""
    store = FakeStore(*volumes)
    clock = FakeClock()
    outcome = None
    with contextlib.suppress(block_storage.BlockStorageError):
        outcome = block_storage.provide_volume(
            store, REQUEST, clock.limit(10), check_mode=True
        )
    assert outcome is not None or volumes, "a missing volume is not an error"
    if outcome is not None:
        is_claimed = any(REQUEST.server_id in volume.owners for volume in volumes)
        assert outcome.changed != is_claimed, outcome
    assert not store.changes, store.changes
    assert not clock.sleeps, clock.sleeps
