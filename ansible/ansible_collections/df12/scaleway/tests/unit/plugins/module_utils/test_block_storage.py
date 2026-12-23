"""Tests of the volume policy with neither Ansible nor HTTP."""

from __future__ import annotations

import dataclasses as dc

import pytest
from ansible_collections.df12.scaleway.plugins.module_utils import block_storage

REQUEST = block_storage.VolumeRequest(
    name="data",
    size_gb=10,
    perf_iops=5000,
    tags=(),
    server_id="server-1",
)
TIMEOUT = 10
DETACHED = block_storage.Volume(
    identifier="volume-1",
    name="data",
    size_gb=10,
    status="available",
    owners=frozenset(),
)


class FakeClock:
    """Time that passes only while something sleeps."""

    def __init__(self) -> None:
        """Start at an arbitrary moment."""
        self.time = 1000.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        """Advance the time and record the sleep."""
        self.sleeps.append(seconds)
        self.time += seconds

    def limit(self, timeout: float) -> block_storage.WaitPolicy:
        """Return a wait policy measured by this clock."""
        return block_storage.WaitPolicy(
            timeout, now=lambda: self.time, sleep=self.sleep
        )


class FakeStore:
    """Hold volumes whose statuses are scripted, and record the changes."""

    def __init__(self, *volumes: block_storage.Volume, statuses: list[str]) -> None:
        """Hold the volumes and the statuses that successive reads report."""
        self.volumes = list(volumes)
        self.statuses = statuses
        self.changes: list[str] = []

    def fetch_named(self, name: str) -> list[block_storage.Volume]:
        """Return the volumes with the name."""
        return [volume for volume in self.volumes if volume.name == name]

    def fetch(self, identifier: str) -> block_storage.Volume:
        """Return the volume with the next status, repeating the last."""
        volume = next(item for item in self.volumes if item.identifier == identifier)
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return dc.replace(volume, status=status)

    def create(self, request: block_storage.VolumeRequest) -> block_storage.Volume:
        """Hold a new volume."""
        self.changes.append(f"create {request.name}")
        volume = dc.replace(DETACHED, name=request.name, status="creating")
        self.volumes.append(volume)
        return volume

    def attach(self, identifier: str, server_id: str) -> None:
        """Record the attachment."""
        self.changes.append(f"attach {identifier} to {server_id}")


def _provide(store: FakeStore, clock: FakeClock) -> block_storage.Outcome:
    """Run the policy outside check mode."""
    return block_storage.provide_volume(
        store, REQUEST, clock.limit(TIMEOUT), check_mode=False
    )


def test_each_transition_is_awaited() -> None:
    """The volume is attached once available, and returned once in use."""
    clock = FakeClock()
    store = FakeStore(
        statuses=["creating", "creating", "available", "updating", "in_use"]
    )
    outcome = _provide(store, clock)
    assert outcome.changed, outcome
    assert outcome.volume is not None, outcome
    assert outcome.volume.status == "in_use", "the attachment must be complete"
    assert store.changes == ["create data", "attach volume-1 to server-1"], (
        store.changes
    )
    assert clock.sleeps == [block_storage.POLL_SECONDS] * 3, clock.sleeps


def test_wait_ends_at_the_timeout() -> None:
    """A stalled volume is polled for the whole timeout and no longer."""
    clock = FakeClock()
    store = FakeStore(statuses=["creating"])
    with pytest.raises(
        block_storage.BlockStorageError,
        match="creating, not available, after 10 seconds",
    ):
        _provide(store, clock)
    assert sum(clock.sleeps) == TIMEOUT, clock.sleeps
    assert store.changes == ["create data"], "an unready volume is not attached"


def test_failed_attachment_is_reported() -> None:
    """A volume that fails while it is attached stops the wait at once."""
    clock = FakeClock()
    store = FakeStore(DETACHED, statuses=["available", "error"])
    with pytest.raises(block_storage.BlockStorageError, match="error status"):
        _provide(store, clock)
    assert not clock.sleeps, "a failed volume does not recover"


def test_concurrent_creation_is_refused_by_the_next_run() -> None:
    """Two runs can each create a volume; a later run does not choose one."""
    store = FakeStore(DETACHED, statuses=["available"])
    store.volumes.append(dc.replace(DETACHED, identifier="volume-2"))
    with pytest.raises(block_storage.BlockStorageError, match="2 volumes are named"):
        _provide(store, FakeClock())
    assert not store.changes, "neither volume may change"


def test_owned_volume_shared_with_another_resource_is_refused() -> None:
    """The instance's own claim does not excuse a second owner."""
    shared = dc.replace(DETACHED, owners=frozenset({"server-1", "server-2"}))
    with pytest.raises(block_storage.BlockStorageError, match="another resource"):
        block_storage.require_suitable([shared], REQUEST)
