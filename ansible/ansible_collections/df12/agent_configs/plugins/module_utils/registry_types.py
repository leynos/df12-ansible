"""Typed inputs, bounded categories, and telemetry for MCP registry updates.

These collection-internal records are shared by the registry lock, document,
and transaction utilities. Categories deliberately omit paths and contents.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path


class RegistryError(Exception):
    """Report one bounded private-registry transaction failure.

    Attributes
    ----------
    args
        Exception arguments whose first string is a stable bracketed category,
        such as ``"[lock-timeout]"`` or ``"[invalid-json]"``. Callers use
        the category to report a safe transaction failure without disclosing
        registry content or paths.
    """


type MonotonicClock = cabc.Callable[[], float]
type Sleeper = cabc.Callable[[float], None]
MAX_LOCK_TIMEOUT_SECONDS = 60.0
LOCK_FAILED = "[lock-failed]"
LOCK_TIMEOUT = "[lock-timeout]"
READ_FAILED = "[read-failed]"
REGISTRY_TOO_LARGE = "[registry-too-large]"
INVALID_JSON = "[invalid-json]"
INVALID_REGISTRY_SHAPE = "[invalid-registry-shape]"
INVALID_MODE = "[invalid-mode]"
WRITE_FAILED = "[write-failed]"
INVALID_MANAGED_SERVER_SET = "[invalid-managed-server-set]"
PRIVATE_MODE = 0o600

type JsonPrimitive = str | int | float | bool | None
type JsonValue = JsonPrimitive | list[JsonValue] | JsonObject
type JsonObject = dict[str, JsonValue]


@dataclasses.dataclass(frozen=True, slots=True)
class LockTimingDependencies:
    """Clock and sleeper dependencies for bounded lock acquisition."""

    monotonic_clock: MonotonicClock
    sleeper: Sleeper


@dataclasses.dataclass(frozen=True, slots=True)
class LockAcquisition:
    """Bounded lock acquisition telemetry for one transaction."""

    descriptor: int
    retries: int
    duration_ms: int


@dataclasses.dataclass(frozen=True, slots=True)
class RegistryTransaction:
    """Inputs for one registry read-merge-write transaction."""

    registry_path: Path
    lock_path: Path
    max_bytes: int
    mode: int
    lock_timeout_seconds: float
    timing: LockTimingDependencies
    check_mode: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class TransactionSpan:
    """Bounded telemetry fields for one registry transaction trace event."""

    lifecycle: str
    outcome: str
    lock_outcome: str
    retries: int
    duration_ms: int


@dataclasses.dataclass(frozen=True, slots=True)
class LockedRegistryUpdate:
    """Describe the completed update while the registry lock is held."""

    changed: bool
    existed: bool
    read_merge_write_duration_ms: int

    @property
    def outcome(self) -> str:
        """Bounded result category for this update."""
        return "updated" if self.changed else "already-converged"
