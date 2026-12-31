"""Tests of the volume policy with neither Ansible nor HTTP."""

from __future__ import annotations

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

if typ.TYPE_CHECKING:
    from ansible_collections.df12.scaleway.tests.unit.plugins.module_utils.fake_volumes import (
        Reading,
    )

TIMEOUT = 10


def _provide(store: FakeStore, clock: FakeClock) -> block_storage.Outcome:
    """Run the policy outside check mode."""
    return block_storage.provide_volume(
        store, REQUEST, clock.limit(TIMEOUT), check_mode=False
    )


def test_each_transition_is_awaited() -> None:
    """The volume is attached once available, and returned once usable."""
    clock = FakeClock()
    store = FakeStore(
        readings=[
            ("creating", None),
            ("creating", None),
            ("available", None),
            ("updating", "attaching"),
            ("in_use", "attaching"),
            ("in_use", "attached"),
        ]
    )
    outcome = _provide(store, clock)
    assert outcome.changed, outcome
    assert outcome.volume is not None, outcome
    assert outcome.volume.owners == {"server-1": "attached"}, (
        "the volume's own status does not prove the attachment"
    )
    assert store.changes == ["create data", "attach volume-1 to server-1"], (
        store.changes
    )
    assert clock.sleeps == [block_storage.POLL_SECONDS] * 4, clock.sleeps


def test_wait_ends_at_the_timeout() -> None:
    """A stalled volume is polled for the whole timeout and no longer."""
    clock = FakeClock()
    store = FakeStore(readings=[("creating", None)])
    with pytest.raises(
        block_storage.BlockStorageError,
        match="creating, not available, after 10 seconds",
    ):
        _provide(store, clock)
    assert sum(clock.sleeps) == TIMEOUT, clock.sleeps
    assert store.changes == ["create data"], "an unready volume is not attached"


@pytest.mark.parametrize("failed", [("error", None), ("in_use", "error")])
def test_failed_attachment_is_reported(failed: Reading) -> None:
    """A failure of the volume or the attachment stops the wait at once."""
    clock = FakeClock()
    store = FakeStore(DETACHED, readings=[("available", None), failed])
    with pytest.raises(block_storage.BlockStorageError, match="error status"):
        _provide(store, clock)
    assert not clock.sleeps, "a failed volume does not recover"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"size_gb": 20}, "holds 20 GB, not 10 GB"),
        ({"owners": {"server-1": "attached", "server-2": "attached"}}, "another"),
    ],
)
@pytest.mark.parametrize(
    ("status", "changes"),
    [("available", []), ("in_use", ["attach volume-1 to server-1"])],
)
def test_volume_changed_during_a_wait_is_refused(
    change: dict[str, typ.Any], message: str, status: str, changes: list[str]
) -> None:
    """A volume that suited the request when listed must still suit it."""
    earlier: list[Reading] = [("available", None)] if changes else []
    owners = {"server-1": "attached"} if changes else {}
    changed = dc.replace(DETACHED, **{"status": status, "owners": owners, **change})
    store = FakeStore(DETACHED, readings=[*earlier, changed])
    with pytest.raises(block_storage.BlockStorageError, match=message):
        _provide(store, FakeClock())
    assert store.changes == changes, "nothing may follow the refusal"


def test_concurrent_creation_is_refused_by_the_next_run() -> None:
    """Two runs can each create a volume; a later run does not choose one."""
    store = FakeStore(DETACHED)
    store.volumes.append(dc.replace(DETACHED, identifier="volume-2"))
    with pytest.raises(block_storage.BlockStorageError, match="2 volumes are named"):
        _provide(store, FakeClock())
    assert not store.changes, "neither volume may change"


def test_owned_volume_shared_with_another_resource_is_refused() -> None:
    """The instance's own claim does not excuse a second owner."""
    shared = dc.replace(
        DETACHED, owners={"server-1": "attached", "server-2": "attached"}
    )
    with pytest.raises(block_storage.BlockStorageError, match="another resource"):
        block_storage.require_suitable([shared], REQUEST)


def test_unfinished_attachment_predicts_no_change() -> None:
    """Check mode agrees with the run that would only wait."""
    volume = dc.replace(DETACHED, owners={"server-1": "attaching"})
    outcome = block_storage.provide_volume(
        FakeStore(volume), REQUEST, FakeClock().limit(TIMEOUT), check_mode=True
    )
    assert outcome == block_storage.Outcome(changed=False, volume=volume), outcome
