"""Tests for the lifetime of the guildmaster stand-in daemon processes."""

from __future__ import annotations

from pathlib import Path

import pytest
from guildmaster_command_doubles import spawn_daemon, stand_in_daemons


def test_a_scope_reaps_every_stand_in_it_started() -> None:
    """Nothing a test starts outlives it, so no process leaks between tests."""
    with stand_in_daemons():
        pids = [spawn_daemon(("--tokens=4",)), spawn_daemon(())]
        assert all(Path(f"/proc/{pid}").exists() for pid in pids), (
            f"a stand-in exited before its scope closed: {pids}"
        )
    assert not any(Path(f"/proc/{pid}").exists() for pid in pids), (
        f"a stand-in outlived its scope: {pids}"
    )


def _fail_after_spawning(pids: list[int]) -> None:
    """Start a stand-in inside a scope, record its PID, then fail."""
    with stand_in_daemons():
        pids.append(spawn_daemon(("--tokens=4",)))
        raise AssertionError


def test_a_scope_reaps_its_stand_ins_after_a_failure() -> None:
    """A failed assertion inside the scope still stops and reaps the process."""
    pids: list[int] = []
    with pytest.raises(AssertionError):
        _fail_after_spawning(pids)
    assert pids, "the failing scope never started its stand-in"
    assert not Path(f"/proc/{pids[0]}").exists(), (
        f"stand-in {pids[0]} outlived a failed scope"
    )


def test_a_stand_in_needs_an_owning_scope() -> None:
    """Starting one with no scope to reap it is refused, not leaked."""
    with pytest.raises(RuntimeError, match="stand_in_daemons"):
        spawn_daemon(("--tokens=4",))
