"""Unit tests for mcp_cli registry lock handling."""

import collections.abc as cabc
import dataclasses
import os
from pathlib import Path
from types import ModuleType

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_document,
    registry_lock,
    registry_types,
)
from conftest import McpCliRegistryTransactionOptions, update_mcp_cli_registry


def test_mcp_cli_open_private_lock_restricts_an_existing_lock_file(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """Opening a pre-existing lock restores owner-only permissions."""
    lock_path = tmp_path / "servers.json.lock"
    lock_path.touch(mode=0o644)
    lock_path.chmod(0o644)

    descriptor = registry_lock._open_private_lock(lock_path)
    try:
        assert lock_path.stat().st_mode & 0o777 == 0o600, (
            "opening the registry lock must restore owner-only permissions"
        )
    finally:
        os.close(descriptor)


def test_mcp_cli_open_private_lock_closes_when_permission_restriction_fails(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A failed post-open permission restriction closes the private descriptor."""
    lock_path = tmp_path / "servers.json.lock"
    closed_descriptors: list[int] = []
    original_close = os.close
    original_error = OSError("fchmod failed")

    def fail_fchmod(descriptor: int, mode: int) -> None:
        """Simulate failure while restricting an existing lock file."""
        raise original_error

    def record_close(descriptor: int) -> None:
        """Record the descriptor closed by the failed permission change."""
        closed_descriptors.append(descriptor)
        original_close(descriptor)

    monkeypatch.setattr(registry_lock.os, "fchmod", fail_fchmod)
    monkeypatch.setattr(registry_lock.os, "close", record_close)

    with pytest.raises(registry_types.RegistryError, match=r"lock-failed") as exc:
        registry_lock._open_private_lock(lock_path)

    assert exc.value.__cause__ is original_error, (
        "the owner-mode failure must preserve its original filesystem cause"
    )
    assert len(closed_descriptors) == 1, (
        "a failed owner-mode restriction must close the opened descriptor"
    )


def test_mcp_cli_acquire_lock_retries_until_flock_succeeds(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A temporarily contended lock retries with the existing interval."""
    attempts: list[tuple[int, int]] = []
    sleeps: list[float] = []

    def contended_then_acquired(descriptor: int, operation: int) -> None:
        """Block the first attempt and acquire the second."""
        attempts.append((descriptor, operation))
        if len(attempts) == 1:
            raise BlockingIOError

    monkeypatch.setattr(registry_lock.fcntl, "flock", contended_then_acquired)

    acquisition = registry_lock.acquire_lock(
        tmp_path / "servers.json.lock",
        1,
        registry_types.LockTimingDependencies(
            monotonic_clock=lambda: 10.0,
            sleeper=sleeps.append,
        ),
    )
    try:
        assert len(attempts) == 2, "one blocked lock attempt must be retried once"
        assert all(
            operation == registry_lock.fcntl.LOCK_EX | registry_lock.fcntl.LOCK_NB
            for _, operation in attempts
        ), "every retry must use the non-blocking exclusive flock operation"
        assert sleeps == [0.1], "a blocked lock must wait for the retry interval"
        assert acquisition.retries == 1, (
            "a successfully contended lock must report one retry"
        )
    finally:
        os.close(acquisition.descriptor)


def test_mcp_cli_acquire_lock_does_not_sleep_after_immediate_success(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """An immediately available zero-timeout lock does not wait before returning."""
    sleeps: list[float] = []

    acquisition = registry_lock.acquire_lock(
        tmp_path / "servers.json.lock",
        0,
        registry_types.LockTimingDependencies(
            monotonic_clock=lambda: 10.0,
            sleeper=sleeps.append,
        ),
    )
    try:
        assert not sleeps, "an immediately available lock must not sleep"
        assert acquisition.retries == 0, (
            "an immediately available lock must report no retries"
        )
    finally:
        registry_lock.fcntl.flock(acquisition.descriptor, registry_lock.fcntl.LOCK_UN)
        os.close(acquisition.descriptor)


def test_mcp_cli_acquire_lock_attempts_a_zero_timeout_lock_once(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A contended zero-timeout lock attempts flock once without sleeping."""
    attempts: list[int] = []
    sleeps: list[float] = []
    closed_descriptors: list[int] = []
    original_close = os.close

    def block_lock(descriptor: int, operation: int) -> None:
        """Keep the one permitted zero-timeout flock attempt contended."""
        attempts.append(descriptor)
        raise BlockingIOError

    def record_close(descriptor: int) -> None:
        """Record the descriptor closed after the zero-timeout contention."""
        closed_descriptors.append(descriptor)
        original_close(descriptor)

    monkeypatch.setattr(registry_lock.fcntl, "flock", block_lock)
    monkeypatch.setattr(registry_lock.os, "close", record_close)

    with pytest.raises(registry_types.RegistryError, match=r"lock-timeout"):
        registry_lock.acquire_lock(
            tmp_path / "servers.json.lock",
            0,
            registry_types.LockTimingDependencies(
                monotonic_clock=lambda: 10.0,
                sleeper=sleeps.append,
            ),
        )

    assert len(attempts) == 1, "zero timeout must still attempt non-blocking flock"
    assert len(closed_descriptors) == 1, (
        "zero-timeout lock contention must close its descriptor exactly once"
    )
    assert not sleeps, "zero-timeout lock contention must not sleep"


@dataclasses.dataclass(frozen=True, slots=True)
class _LockFailureCase:
    """Injected clock and flock failure for one acquisition error path."""

    flock_exception_factory: cabc.Callable[[], OSError]
    clock_values: tuple[float, ...]
    expected_category: str


def _flock_error() -> OSError:
    """Return the injected non-contention flock failure."""
    return OSError("unable to acquire lock")


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _LockFailureCase(
                BlockingIOError,
                (10.0, 10.0, 11.0, 11.0),
                "lock-timeout",
            ),
            id="timeout",
        ),
        pytest.param(
            _LockFailureCase(
                _flock_error,
                (10.0, 10.0),
                "lock-failed",
            ),
            id="flock_failure",
        ),
    ],
)
def test_mcp_cli_acquire_lock_closes_on_failure(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
    case: _LockFailureCase,
) -> None:
    """Every unsuccessful lock acquisition closes the open descriptor once."""
    closed_descriptors: list[int] = []
    original_close = os.close
    monotonic_values = iter(case.clock_values)

    def fail_flock(descriptor: int, operation: int) -> None:
        """Inject the requested failure for one non-blocking flock attempt."""
        raise case.flock_exception_factory()

    def record_close(descriptor: int) -> None:
        """Record and perform descriptor cleanup."""
        closed_descriptors.append(descriptor)
        original_close(descriptor)

    monkeypatch.setattr(registry_lock.fcntl, "flock", fail_flock)
    monkeypatch.setattr(registry_lock.os, "close", record_close)

    with pytest.raises(registry_types.RegistryError, match=case.expected_category):
        registry_lock.acquire_lock(
            tmp_path / "servers.json.lock",
            1,
            registry_types.LockTimingDependencies(
                monotonic_clock=lambda: next(monotonic_values),
                sleeper=lambda _: None,
            ),
        )

    assert len(closed_descriptors) == 1, (
        "every failed acquisition must close its descriptor exactly once"
    )


def test_mcp_cli_acquire_lock_does_not_retry_after_its_deadline(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A lock released after the deadline cannot make the transaction succeed."""
    attempts: list[int] = []
    monotonic_values = iter((10.0, 10.0, 11.0))

    def contended_then_available(descriptor: int, operation: int) -> None:
        """Make a second flock attempt succeed only if the deadline is ignored."""
        attempts.append(descriptor)
        if len(attempts) == 1:
            raise BlockingIOError

    monkeypatch.setattr(registry_lock.fcntl, "flock", contended_then_available)

    with pytest.raises(registry_types.RegistryError, match=r"lock-timeout"):
        registry_lock.acquire_lock(
            tmp_path / "servers.json.lock",
            1,
            registry_types.LockTimingDependencies(
                monotonic_clock=lambda: next(monotonic_values),
                sleeper=lambda _: None,
            ),
        )

    assert len(attempts) == 1, "the deadline must be checked before retrying flock"


def test_mcp_cli_update_registry_owns_successful_lock_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """Only the complete transaction releases and closes a successful lock."""
    path = tmp_path / "servers.json"
    lock_path = path.with_suffix(path.suffix + ".lock")
    descriptor = registry_lock._open_private_lock(lock_path)
    released: list[int] = []
    closed: list[int] = []
    original_close = os.close
    timing = registry_types.LockTimingDependencies(
        monotonic_clock=lambda: 1.0,
        sleeper=lambda _: pytest.fail("a successful transaction must not sleep"),
    )

    def acquire(
        requested_lock_path: Path,
        timeout_seconds: float,
        received_timing: object,
    ) -> object:
        """Return lock telemetry whose descriptor lifecycle the transaction owns."""
        assert requested_lock_path == lock_path, (
            "update_registry must acquire the registry lock path; "
            f"got {requested_lock_path!r}"
        )
        assert timeout_seconds == 1, (
            "update_registry must use the configured one-second timeout; "
            f"got {timeout_seconds!r}"
        )
        assert received_timing is timing, (
            "update_registry must pass the transaction's injected timing dependencies"
        )
        return registry_types.LockAcquisition(
            descriptor=descriptor,
            retries=0,
            duration_ms=0,
        )

    def record_flock(lock_descriptor: int, operation: int) -> None:
        """Record the transaction's successful unlock without changing its result."""
        if operation == registry_lock.fcntl.LOCK_UN:
            released.append(lock_descriptor)

    def record_close(lock_descriptor: int) -> None:
        """Record the successful descriptor close while preserving cleanup."""
        if lock_descriptor == descriptor:
            closed.append(lock_descriptor)
        original_close(lock_descriptor)

    monkeypatch.setattr(registry_lock, "acquire_lock", acquire)
    monkeypatch.setattr(registry_lock.fcntl, "flock", record_flock)
    monkeypatch.setattr(registry_lock.os, "close", record_close)

    result = update_mcp_cli_registry(
        registry_helper,
        path,
        {"managed": {"command": "managed"}},
        options=McpCliRegistryTransactionOptions(timing=timing),
    )

    assert result["changed"] is True, (
        f"successful registry transaction must report changed, got {result!r}"
    )
    assert released == [descriptor], "update_registry must release its successful lock"
    assert closed == [descriptor], "update_registry must close its successful lock"


@pytest.mark.parametrize("value", ["0600", "600"])
def test_mcp_cli_mode_parser_accepts_only_the_private_registry_mode(
    registry_helper: ModuleType,
    value: str,
) -> None:
    """The module accepts either octal spelling of the required private mode."""
    assert registry_document.parse_mode(value) == 0o600, (
        "the private registry mode must parse to 0o600"
    )


@pytest.mark.parametrize("value", ["0000", "0644", "0777", "6000", "abc"])
def test_mcp_cli_mode_parser_rejects_nonprivate_or_invalid_modes(
    registry_helper: ModuleType,
    value: str,
) -> None:
    """The module rejects every mode other than the owner-private registry mode."""
    with pytest.raises(registry_types.RegistryError, match=r"invalid-mode"):
        registry_document.parse_mode(value)
