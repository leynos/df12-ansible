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
    request=st.just(REQUEST),
    state=st.sampled_from([block_storage.AVAILABLE, block_storage.ATTACHED]),
)
TIMEOUTS = st.integers(min_value=0, max_value=30)
HEALTHY = st.sampled_from(["attaching", "attached", "detaching"])
SIZES = st.integers(min_value=1, max_value=10_000)
SERVERS = st.uuids().map(str)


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


@given(
    earlier=st.lists(st.sampled_from(["creating", "updating"]), max_size=5),
    latest=VOLUMES,
    goal=GOALS,
)
def test_wait_accepts_only_a_suitable_volume(
    earlier: list[str], latest: block_storage.Volume, goal: block_storage.Goal
) -> None:
    """The volume a wait returns meets the request at that moment."""
    store = FakeStore(
        DETACHED, readings=[*((status, None) for status in earlier), latest]
    )
    returned = None
    with contextlib.suppress(block_storage.BlockStorageError):
        returned = block_storage.wait_for_state(
            store, DETACHED, goal, FakeClock().limit(1000)
        )
    is_goal = block_storage.state_for(latest, REQUEST.server_id) == goal.state
    is_suitable = latest.size_gb == REQUEST.size_gb and "server-2" not in latest.owners
    assert (returned is latest) == (is_goal and is_suitable), returned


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


@given(
    goal=GOALS,
    earlier=st.lists(
        st.tuples(
            st.sampled_from(["creating", "updating", "snapshotting"]),
            st.none() | HEALTHY,
        ),
        max_size=20,
    ),
    failed=st.sampled_from([("error", None), ("error", "attached")])
    | st.just(("in_use", "error")),
)
def test_observed_error_ends_the_wait(
    goal: block_storage.Goal, earlier: list[Reading], failed: Reading
) -> None:
    """An error is final, even if the next reading would be the goal."""
    success: Reading = (
        ("in_use", "attached")
        if goal.state == block_storage.ATTACHED
        else ("available", None)
    )
    # The store repeats its last reading, so a second one reveals a single read.
    store = FakeStore(DETACHED, readings=[*earlier, failed, success, success])
    with pytest.raises(block_storage.BlockStorageError, match="error status"):
        block_storage.wait_for_state(store, DETACHED, goal, FakeClock().limit(1000))
    assert store.readings == [success, success], "nothing may be read after the error"


@given(wanted=SIZES, extra_bytes=st.integers(-(10**9), 10**12))
def test_only_the_exact_size_is_accepted(wanted: int, extra_bytes: int) -> None:
    """Any difference in size is refused, however small."""
    request = dc.replace(REQUEST, size_gb=wanted)
    same = dc.replace(DETACHED, size_gb=wanted)
    assert block_storage.require_suitable([same], request) is same, same
    if extra_bytes:
        other = dc.replace(DETACHED, size_gb=wanted + extra_bytes / 10**9)
        with pytest.raises(block_storage.BlockStorageError, match="does not resize"):
            block_storage.require_suitable([other], request)


@given(
    server_id=SERVERS,
    own=st.none() | HEALTHY,
    foreign=st.dictionaries(SERVERS, HEALTHY, max_size=3),
)
def test_any_foreign_owner_is_refused(
    server_id: str, own: str | None, foreign: dict[str, str]
) -> None:
    """Only the requested instance may already use the volume."""
    foreign.pop(server_id, None)
    owners = foreign if own is None else {**foreign, server_id: own}
    request = dc.replace(REQUEST, server_id=server_id)
    volume = dc.replace(DETACHED, owners=owners)
    if not foreign:
        assert block_storage.require_suitable([volume], request) is volume, volume
        return
    with pytest.raises(block_storage.BlockStorageError, match="another resource"):
        block_storage.require_suitable([volume], request)
