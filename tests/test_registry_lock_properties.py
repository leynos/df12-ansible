"""Generate bounded registry lock contention and descriptor ownership cases."""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import os
import tempfile
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_lock,
    registry_types,
)
from hypothesis import example, given, settings
from hypothesis import strategies as st


@dataclasses.dataclass(slots=True)
class _LockTrace:
    """Own the simulated scheduler, contention sequence, and descriptor evidence."""

    blocked_attempts: int
    overshoot_seconds: float
    clock: float = 0.0
    attempts: list[tuple[int, float]] = dataclasses.field(default_factory=list)
    sleeps: list[tuple[float, float]] = dataclasses.field(default_factory=list)
    closed: list[int] = dataclasses.field(default_factory=list)
    original_close: cabc.Callable[[int], None] = dataclasses.field(
        default_factory=lambda: os.close
    )

    def acquire(self, descriptor: int) -> bool:
        """Record contention against a real descriptor.

        Parameters
        ----------
        descriptor
            Open descriptor whose simulated availability is being queried.

        Returns
        -------
        bool
            Whether the generated blocked-attempt count has been exhausted.
        """
        os.fstat(descriptor)
        self.attempts.append((descriptor, self.clock))
        return len(self.attempts) > self.blocked_attempts

    def sleep(self, duration: float) -> None:
        """Record a retry sleep and simulate scheduler delay.

        Parameters
        ----------
        duration
            Requested sleep, which advances the virtual clock before overshoot.
        """
        self.sleeps.append((duration, self.clock))
        self.clock += duration + self.overshoot_seconds

    def close(self, descriptor: int) -> None:
        """Record and perform real descriptor cleanup.

        Parameters
        ----------
        descriptor
            Descriptor whose ownership is being released.
        """
        self.closed.append(descriptor)
        self.original_close(descriptor)


def _assert_acquired_descriptor(
    trace: _LockTrace, result: registry_types.LockAcquisition
) -> None:
    """Check successful ownership and telemetry while guaranteeing caller cleanup."""
    try:
        assert len(trace.attempts) == trace.blocked_attempts + 1, (
            "success should follow exactly the configured blocked attempts"
        )
        assert result.duration_ms == int(trace.clock * 1000), (
            "reported duration should include all elapsed virtual time"
        )
        assert result.retries == len(trace.attempts) - 1, (
            "retry count should equal the number of failed lock attempts"
        )
        assert not trace.closed, (
            "successful acquisition should leave descriptor cleanup to its caller"
        )
        os.fstat(result.descriptor)
        assert result.descriptor == trace.attempts[0][0], (
            "successful acquisition should transfer the first descriptor to its caller"
        )
    finally:
        os.close(result.descriptor)
    assert trace.closed == [result.descriptor], (
        "the caller should close the transferred descriptor exactly once"
    )


def _assert_timeout_cleanup(
    trace: _LockTrace, timeout: float, failure: registry_types.RegistryError
) -> None:
    """Check the timeout category and the failed acquisition's descriptor cleanup."""
    assert str(failure) == registry_types.LOCK_TIMEOUT, (
        "deadline exhaustion should report the lock timeout error"
    )
    assert len(trace.attempts) <= trace.blocked_attempts, (
        "timeout must stop within the blocked-attempt bound"
    )
    assert trace.closed == [trace.attempts[0][0]], (
        "timeout should close the opened descriptor exactly once"
    )
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(trace.attempts[0][0])
    assert trace.clock >= timeout, (
        "the virtual clock should reach the configured timeout"
    )


def _assert_retry_timing(trace: _LockTrace, timeout: float) -> None:
    """Check retry scheduling against the interval and total deadline budget."""
    assert trace.attempts[0][1] == 0, (
        "the first lock attempt should start at the initial clock time"
    )
    assert all(attempted_at < timeout for _, attempted_at in trace.attempts[1:]), (
        "every retry should start before the deadline"
    )
    assert all(
        0 < duration <= min(0.1, timeout - started)
        for duration, started in trace.sleeps
    ), "each retry sleep should fit the interval and remaining deadline"
    assert len(trace.attempts) <= len(trace.sleeps) + 1, (
        "attempts must not exceed sleeps plus the initial attempt"
    )
    assert len(trace.sleeps) <= len(trace.attempts), (
        "retry sleeps should not outnumber lock attempts"
    )


# Lock timing is injected; host filesystem latency is not under test.
@example(blocked_attempts=1, timeout_ms=0, overshoot_ms=0)
@example(blocked_attempts=1, timeout_ms=100, overshoot_ms=1)
@given(
    blocked_attempts=st.integers(0, 12),
    timeout_ms=st.integers(0, 1200),
    overshoot_ms=st.integers(0, 200),
)
@settings(deadline=None)
def test_lock_contention_obeys_deadline_and_descriptor_ownership(
    blocked_attempts: int, timeout_ms: int, overshoot_ms: int
) -> None:
    """Generated contention never retries after the deadline or leaks a descriptor.

    Sleep requests remain within both the retry interval and remaining budget,
    even when a scheduler advances the injected clock beyond its requested
    sleep. A successful acquisition transfers its open descriptor to the caller;
    timeout closes the descriptor exactly once before reporting failure.
    """
    trace = _LockTrace(blocked_attempts, overshoot_ms / 1000)
    timeout = timeout_ms / 1000
    with tempfile.TemporaryDirectory(prefix="registry-property-") as directory:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(registry_lock, "_try_acquire_exclusive_lock", trace.acquire)
            patch.setattr(registry_lock.os, "close", trace.close)
            timing = registry_types.LockTimingDependencies(
                monotonic_clock=lambda: trace.clock, sleeper=trace.sleep
            )
            try:
                result = registry_lock.acquire_lock(
                    Path(directory) / "registry.lock", timeout, timing
                )
            except registry_types.RegistryError as error:
                _assert_timeout_cleanup(trace, timeout, error)
            else:
                assert result is not None, (
                    "a non-timeout run should return an acquired lock result"
                )
                _assert_acquired_descriptor(trace, result)
            _assert_retry_timing(trace, timeout)
