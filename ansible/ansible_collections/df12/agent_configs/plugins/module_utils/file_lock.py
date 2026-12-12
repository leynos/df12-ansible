"""Provide bounded advisory locks for collection-owned file transactions.

Locks coordinate cooperating processes on a Linux managed host. They do not
protect against a malicious process running as the same account.
"""

from __future__ import annotations

import contextlib
import os
import time
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_lock,
    registry_types,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


@contextlib.contextmanager
def exclusive_lock(path: Path, timeout: float = 60) -> cabc.Iterator[None]:
    """Hold a private exclusive flock for the duration of a transaction.

    Parameters
    ----------
    path
        Lock path in an existing private lock directory.
    timeout
        Maximum acquisition wait in seconds; acquisition is attempted once
        even when zero.

    Yields
    ------
    None
        Control while the descriptor holds the lock.

    Raises
    ------
    TimeoutError
        Contention exceeds the bounded acquisition deadline.
    OSError
        Opening or restricting the private lock fails.
    """
    try:
        acquisition = registry_lock.acquire_lock(
            path,
            timeout,
            registry_types.LockTimingDependencies(time.monotonic, time.sleep),
        )
    except registry_types.RegistryError as exc:
        if exc.args[0] == registry_types.LOCK_TIMEOUT:
            message = "Timed out acquiring skill repository lock"
            raise TimeoutError(message) from exc
        message = "Unable to acquire skill repository lock"
        raise OSError(message) from exc
    try:
        yield
    finally:
        os.close(acquisition.descriptor)
