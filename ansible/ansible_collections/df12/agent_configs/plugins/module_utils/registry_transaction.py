"""Own MCP registry locking, update transactions, and private telemetry.

Both the Ansible adapter and concurrency tests enter through update_registry;
this utility releases successful locks and emits only bounded timing labels.
"""

from __future__ import annotations

import collections.abc as cabc
import fcntl
import os
import sys

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_document,
    registry_lock,
    registry_types,
)

_TRANSACTION_START_SPAN = registry_types.TransactionSpan(
    lifecycle="start",
    outcome="start",
    lock_outcome="not-attempted",
    retries=0,
    duration_ms=0,
)


def _emit_transaction_span(span: registry_types.TransactionSpan) -> None:
    """Emit one bounded, path-free registry transaction trace event."""
    print(
        "trace=mcp-cli span=registry-transaction operation=registry-update "
        f"lifecycle={span.lifecycle} outcome={span.outcome} "
        f"lock={span.lock_outcome} retry_count={span.retries} "
        f"duration_ms={span.duration_ms}",
        file=sys.stderr,
    )


def _apply_locked_registry_update(
    transaction: registry_types.RegistryTransaction,
    managed_servers: cabc.Mapping[str, registry_types.JsonValue],
) -> registry_types.LockedRegistryUpdate:
    """Read, merge, and conditionally write the registry while holding its lock.

    Returns
    -------
    registry_types.LockedRegistryUpdate
        Changed state, existence, and bounded transaction timing.

    """
    started = transaction.timing.monotonic_clock()
    current, existed = registry_document.read_registry(
        transaction.registry_path, transaction.max_bytes
    )
    merged = registry_document.merge_registry(current, managed_servers)
    content = registry_document.render_registry(merged)
    current_content = registry_document.render_registry(current)
    mode_changed = registry_document.registry_mode_changed(
        transaction.registry_path, transaction.mode
    )
    changed = content != current_content or mode_changed
    if changed and not transaction.check_mode:
        registry_document.atomic_write(
            transaction.registry_path, content, transaction.mode
        )
    return registry_types.LockedRegistryUpdate(
        changed=changed,
        existed=existed,
        read_merge_write_duration_ms=registry_lock.elapsed_milliseconds(
            started,
            transaction.timing,
        ),
    )


def _transaction_result(
    transaction_started: float,
    transaction: registry_types.RegistryTransaction,
    lock_acquisition: registry_types.LockAcquisition | None,
    update: registry_types.LockedRegistryUpdate,
) -> dict[str, registry_types.JsonValue]:
    """Build the bounded successful registry transaction result.

    Returns
    -------
    dict[str, registry_types.JsonValue]
        Changed state, registry state, and bounded transaction metrics.
    """
    return {
        "changed": update.changed,
        "registry_state": "existing" if update.existed else "new",
        "metrics": {
            "lock": {
                "outcome": (
                    "not-attempted"
                    if lock_acquisition is None
                    else "contended"
                    if lock_acquisition.retries
                    else "acquired"
                ),
                "retries": 0 if lock_acquisition is None else lock_acquisition.retries,
                "duration_ms": (
                    0 if lock_acquisition is None else lock_acquisition.duration_ms
                ),
            },
            "read_merge_write": {
                "outcome": update.outcome,
                "duration_ms": update.read_merge_write_duration_ms,
            },
            "transaction": {
                "outcome": update.outcome,
                "duration_ms": registry_lock.elapsed_milliseconds(
                    transaction_started,
                    transaction.timing,
                ),
            },
        },
    }


def update_registry(
    transaction: registry_types.RegistryTransaction,
    managed_servers: cabc.Mapping[str, registry_types.JsonValue],
) -> dict[str, registry_types.JsonValue]:
    """Run one complete locked registry read-merge-write transaction.

    Parameters
    ----------
    transaction
        Private inputs that bound the registry transaction.
    managed_servers
        Managed server definitions to merge into the registry.

    Returns
    -------
    dict[str, registry_types.JsonValue]
        Changed state, registry state, and bounded transaction metrics.

    Raises
    ------
    registry_types.RegistryError
        If the locked transaction cannot complete safely.

    """
    transaction_started = transaction.timing.monotonic_clock()
    lock_acquisition: registry_types.LockAcquisition | None = None
    lock_outcome = "not-attempted"
    retries = 0
    outcome = "failed"
    _emit_transaction_span(_TRANSACTION_START_SPAN)
    try:
        if not isinstance(managed_servers, cabc.Mapping):
            raise registry_types.RegistryError(
                registry_types.INVALID_MANAGED_SERVER_SET
            )
        if not transaction.check_mode:
            lock_acquisition = registry_lock.acquire_lock(
                transaction.lock_path,
                transaction.lock_timeout_seconds,
                transaction.timing,
            )
            retries = lock_acquisition.retries
            lock_outcome = "contended" if retries else "acquired"
        update = _apply_locked_registry_update(
            transaction,
            managed_servers,
        )
        outcome = update.outcome
        return _transaction_result(
            transaction_started,
            transaction,
            lock_acquisition,
            update,
        )
    finally:
        if lock_acquisition is not None:
            fcntl.flock(lock_acquisition.descriptor, fcntl.LOCK_UN)
            os.close(lock_acquisition.descriptor)
        _emit_transaction_span(
            registry_types.TransactionSpan(
                lifecycle="finish",
                outcome=outcome,
                lock_outcome=lock_outcome,
                retries=retries,
                duration_ms=registry_lock.elapsed_milliseconds(
                    transaction_started, transaction.timing
                ),
            )
        )
