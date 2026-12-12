"""Unit contracts for the automatic-recovery stop evidence.

The recovery queues the cache start with ``--no-block`` and releases the cache
hold before systemd publishes the new main process. A single reading therefore
races the start job: it can see the stopped service (pid zero) even though the
restart is already accepted. The evidence must poll for a different running
process instead.
"""

from __future__ import annotations

import types

import pytest
from cached_fixture_modules import load_fixture


@pytest.fixture(name="driver")
def driver_fixture(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Load the automatic-recovery driver with its scenario package stubbed."""
    return load_fixture(monkeypatch, "cached_starved_under_test", "cached_starved.py")


def test_the_restart_evidence_waits_for_a_new_main_process(
    driver: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A queued start reports caching before systemd publishes its main pid."""
    readings = iter([0, 14319, 20001])
    monkeypatch.setattr(driver, "_cache_main_pid", lambda: next(readings))
    monkeypatch.setattr(driver.time, "sleep", lambda _seconds: None)

    after = driver._await_cache_pid(different_from=14319)

    assert after == 20001, "the helper must skip the stopped and unchanged readings"


def test_the_restart_evidence_fails_when_no_new_process_appears(
    driver: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cache that never restarts must fail the exercise, not pass with zero."""
    monkeypatch.setattr(driver, "_cache_main_pid", lambda: 14319)
    monkeypatch.setattr(driver.time, "sleep", lambda _seconds: None)
    ticks = iter(range(1000))
    monkeypatch.setattr(driver.time, "monotonic", lambda: float(next(ticks)))

    with pytest.raises(driver.RecoveryError, match="did not start a new main process"):
        driver._await_cache_pid(different_from=14319)
