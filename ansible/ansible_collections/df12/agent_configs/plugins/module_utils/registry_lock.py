"""Acquire private MCP registry locks with bounded, injected retry timing.

Keep acquisition separate from transaction cleanup: callers own a successful
descriptor, while unsuccessful acquisition closes it before raising.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_types,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


def elapsed_milliseconds(
    start: float, timing: registry_types.LockTimingDependencies
) -> int:
    """Measure elapsed duration with the transaction's injected clock.

    Parameters
    ----------
    start : float
        Starting timestamp from the same monotonic clock.
    timing : registry_types.LockTimingDependencies
        Clock and sleeper shared by lock acquisition and transaction metrics.

    Returns
    -------
    int
        Elapsed milliseconds truncated to an integer and clamped to zero.
    """
    return max(0, int((timing.monotonic_clock() - start) * 1000))


def _open_private_lock(lock_path: Path) -> int:
    """Open and restrict the registry lock to its owner.

    Returns
    -------
    int
        Open file descriptor for the private lock.

    Raises
    ------
    registry_types.RegistryError
        If the lock cannot be opened or restricted.
    """
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        raise registry_types.RegistryError(registry_types.LOCK_FAILED) from exc
    try:
        os.fchmod(descriptor, 0o600)
    except OSError as exc:
        with contextlib.suppress(OSError):
            os.close(descriptor)
        raise registry_types.RegistryError(registry_types.LOCK_FAILED) from exc
    return descriptor


def _try_acquire_exclusive_lock(descriptor: int) -> bool:
    """Attempt to acquire the exclusive lock without blocking.

    Returns
    -------
    bool
        Whether the lock was acquired immediately.

    Raises
    ------
    registry_types.RegistryError
        If the lock operation fails for a reason other than contention.
    """
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    except OSError as exc:
        raise registry_types.RegistryError(registry_types.LOCK_FAILED) from exc
    return True


def _wait_for_lock_retry(
    deadline: float, timing: registry_types.LockTimingDependencies
) -> None:
    """Wait for one lock retry without passing the acquisition deadline.

    Raises
    ------
    registry_types.RegistryError
        If the acquisition deadline has elapsed.
    """
    remaining_seconds = deadline - timing.monotonic_clock()
    if remaining_seconds <= 0:
        raise registry_types.RegistryError(registry_types.LOCK_TIMEOUT) from None
    timing.sleeper(min(0.1, remaining_seconds))
    if timing.monotonic_clock() >= deadline:
        raise registry_types.RegistryError(registry_types.LOCK_TIMEOUT) from None


def acquire_lock(
    lock_path: Path,
    timeout_seconds: float,
    timing: registry_types.LockTimingDependencies,
) -> registry_types.LockAcquisition:
    """Acquire a private registry lock within a bounded retry deadline.

    Parameters
    ----------
    lock_path : Path
        Advisory lock file in an existing directory, restricted to mode ``0600``.
    timeout_seconds : float
        Validated non-negative wait limit. Zero still attempts acquisition once.
    timing : registry_types.LockTimingDependencies
        Injected monotonic clock and sleeper used to bound retry timing.

    Returns
    -------
    registry_types.LockAcquisition
        Open locked descriptor, retry count, and elapsed milliseconds. The
        caller owns releasing and closing a successfully acquired descriptor.

    Raises
    ------
    registry_types.RegistryError
        If acquisition fails or reaches its deadline, using only the bounded
        ``[lock-failed]`` or ``[lock-timeout]`` category.

    Notes
    -----
    Retries sleep for at most 0.1 seconds and never occur after the deadline.
    Failed acquisition closes its descriptor before propagating the error.
    """
    descriptor = _open_private_lock(lock_path)
    started = timing.monotonic_clock()
    deadline = started + timeout_seconds
    retries = 0
    try:
        while True:
            if _try_acquire_exclusive_lock(descriptor):
                return registry_types.LockAcquisition(
                    descriptor=descriptor,
                    retries=retries,
                    duration_ms=elapsed_milliseconds(started, timing),
                )
            _wait_for_lock_retry(deadline, timing)
            retries += 1
    except registry_types.RegistryError:
        os.close(descriptor)
        raise
