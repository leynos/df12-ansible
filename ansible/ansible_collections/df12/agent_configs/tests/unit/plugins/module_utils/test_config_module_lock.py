"""Tests for the module-boundary adapter around the configuration file lock."""

from __future__ import annotations

import collections.abc as cabc
import fcntl
import json
import os
import threading
import time
import unittest.mock as mock  # ruff: ignore[manual-from-import] - module alias required by .rules/python-typing.md.
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_lock,
    config_module_lock,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    ModuleFailureError,
    RecordingModule,
)

# An extra field would make the event unbounded, so the exact set is part of
# the contract rather than an implementation detail.
_START_FIELDS = frozenset({
    "operation",
    "phase",
    "check_mode",
    "span",
    "correlation_id",
})


def _events(module: RecordingModule) -> list[dict[str, object]]:
    """Decode the structured log events recorded by a fake module."""
    return [json.loads(line) for line in module.logs]


def _hold_lock(
    module: RecordingModule,
    path: Path,
    monotonic: cabc.Callable[[], float] = time.monotonic,
) -> None:
    """Run one empty locked transaction in a worker thread."""
    with common.module_file_lock(
        module, str(path), runtime=config_module_lock.LockRuntime(monotonic=monotonic)
    ):
        pass


def test_module_file_lock_logs_start_and_finish(tmp_path: Path) -> None:
    """A successful transaction records correlated start, span and finish events."""
    module = RecordingModule()

    with common.module_file_lock(module, str(tmp_path / "config.json")):
        pass

    start, span, finish = _events(module)
    correlation_id = start["correlation_id"]
    assert isinstance(correlation_id, str), (
        "the start event should open a correlated transaction"
    )
    assert correlation_id, "the correlation id should identify the transaction"
    assert frozenset(start) == _START_FIELDS, (
        "the start event should carry only bounded fields"
    )
    assert start["operation"] == "file_lock", "the start event should name the lock"
    assert start["phase"] == "start", "the start event should open the transaction"
    assert start["check_mode"] is False, "a normal run should record check_mode off"
    assert start["span"] == "configuration-lock", (
        "the start event should open the lock's span"
    )
    assert span["phase"] == "span", "the transaction should record its span"
    assert span["correlation_id"] == correlation_id, (
        "the span record should share the transaction's correlation id"
    )
    assert span["outcome"] == "acquired", "the span should name the outcome"
    assert isinstance(span["duration_ms"], int), "the span should time the lock"
    assert span["duration_ms"] == span["total_ms"], (
        "the span duration should be the transaction total"
    )
    assert finish["phase"] == "finish", "the transaction should record a finish event"
    assert finish["correlation_id"] == correlation_id, (
        "the finish event should share the transaction's correlation id"
    )
    assert finish["outcome"] == "acquired", "an uncontended lock should be acquired"
    assert finish["counters"] == {"lock_acquired": 1}, (
        "the finish event should increment the outcome's bounded counter"
    )
    assert isinstance(finish["wait_ms"], int), "the finish event should time the wait"
    assert isinstance(finish["total_ms"], int), "the finish event should time the lock"
    assert finish["total_ms"] >= finish["wait_ms"], (
        "the total duration should include the wait"
    )


def test_module_file_lock_uses_the_injected_correlation_id(tmp_path: Path) -> None:
    """The runtime's id source names the transaction in every event."""
    module = RecordingModule()

    with common.module_file_lock(
        module,
        str(tmp_path / "config.json"),
        runtime=config_module_lock.LockRuntime(new_id=lambda: "fixed-id"),
    ):
        pass

    assert {event["correlation_id"] for event in _events(module)} == {"fixed-id"}, (
        "every event should carry the injected correlation id"
    )


def test_module_file_lock_reports_through_the_injected_observer(
    tmp_path: Path,
) -> None:
    """The observer sees the transaction open, wait and close."""
    calls: list[str] = []

    class RecordingObserver:
        """Record the callbacks the lock adapter makes."""

        def started(self) -> None:
            """Record the span opening."""
            calls.append("started")

        def wait_started(self) -> None:
            """Record the start of a blocking acquisition."""
            calls.append("wait-started")

        def closed(self, report: object, *, outcome: str) -> None:
            """Record the closing outcome."""
            calls.append(f"closed:{outcome}")

    def build_observer(_module: object, _correlation_id: str) -> RecordingObserver:
        """Return an observer that records into the enclosing list."""
        return RecordingObserver()

    module = RecordingModule()
    runtime = config_module_lock.LockRuntime(observer_factory=build_observer)

    with common.module_file_lock(
        module, str(tmp_path / "config.json"), runtime=runtime
    ):
        pass

    assert calls == ["started", "closed:acquired"], (
        "the injected observer should receive the transaction's lifecycle"
    )


def test_module_file_lock_reports_acquired_when_a_free_lock_is_slow(
    tmp_path: Path,
) -> None:
    """A free lock stays ``acquired`` however long its acquisition takes."""
    module = RecordingModule()
    # The locked path reads the clock four times: transaction start, wait
    # start, wait end, and transaction end.
    readings = iter([0.0, 0.0, 0.25, 0.5])

    with common.module_file_lock(
        module,
        str(tmp_path / "config.json"),
        runtime=config_module_lock.LockRuntime(monotonic=lambda: next(readings)),
    ):
        pass

    finish = _events(module)[-1]
    assert finish["outcome"] == "acquired", (
        "a free lock must not be reported as contended because of timing noise"
    )
    assert finish["wait_ms"] == 250, "the wait should still be measured"
    assert finish["total_ms"] == 500, "the total should cover the whole transaction"


def test_module_file_lock_reports_an_unreadable_parent(tmp_path: Path) -> None:
    """A parent the lock cannot inspect fails through the module boundary."""
    if os.geteuid() == 0:
        pytest.skip("root bypasses directory permission checks")
    unreadable = tmp_path / "unreadable"
    unreadable.mkdir()
    unreadable.chmod(0o000)
    module = RecordingModule()
    try:
        with pytest.raises(ModuleFailureError, match="file_lock failed"):
            with common.module_file_lock(
                module, str(unreadable / "child" / "config.json")
            ):
                pytest.fail("the protected body must not run after lock failure")
    finally:
        unreadable.chmod(0o700)

    finish = next(event for event in _events(module) if event.get("phase") == "finish")
    assert finish["outcome"] == "open-failed", (
        "an unreadable parent should be reported as a lock open failure"
    )
    assert finish["counters"] == {"lock_open_failed": 1}, (
        "the open failure should increment its own bounded counter"
    )


def test_module_file_lock_reports_contention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A transaction that waits for another holder reports contention."""
    path = tmp_path / "config.json"
    lock_path = path.with_name(f"{path.name}.lock")
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    module = RecordingModule()
    executor = ThreadPoolExecutor(max_workers=1)
    contended = threading.Event()
    original_flock = fcntl.flock

    def observe_flock(fd: int, operation: int) -> None:
        """Signal once the non-blocking probe has detected the held lock."""
        try:
            original_flock(fd, operation)
        except BlockingIOError:
            if operation == fcntl.LOCK_EX | fcntl.LOCK_NB:
                contended.set()
            raise

    monkeypatch.setattr(config_lock.fcntl, "flock", observe_flock)
    # The worker reads the clock at start, wait start, wait end, and finish.
    # Fixed readings make the reported wait independent of scheduling.
    readings = iter([0.0, 100.0, 101.5, 102.0])
    original_flock(lock_fd, fcntl.LOCK_EX)
    try:
        future = executor.submit(_hold_lock, module, path, lambda: next(readings))
        assert contended.wait(timeout=5), "the worker should detect the held lock"
        assert not future.done(), "the worker must block while the lock is held"
    finally:
        original_flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)
    try:
        future.result(timeout=5)
    finally:
        executor.shutdown(wait=True)

    events = _events(module)
    assert [event["phase"] for event in events] == [
        "start",
        "wait-started",
        "span",
        "finish",
    ], "a blocked acquisition should mark the wait before the transaction ends"
    assert events[1]["operation"] == "file_lock", (
        "the wait event should name the operation it blocks"
    )
    assert events[1]["correlation_id"] == events[0]["correlation_id"], (
        "the wait event should belong to the same correlated transaction"
    )
    finish = events[-1]
    assert finish["outcome"] == "contended", "a blocked acquisition is contention"
    assert finish["wait_ms"] == 1500, "the wait should cover the blocked interval"
    assert finish["counters"] == {"lock_contended": 1}, (
        "contention should increment its own bounded counter"
    )


def test_module_file_lock_reports_lock_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Translate low-level lock errors into the module's failure response."""
    path = tmp_path / "config.json"
    module = RecordingModule()

    def fail_lock(_path: str, *, check_mode: bool, **_kwargs: object) -> None:
        """Raise a controlled low-level lock error."""
        assert check_mode is False, "normal mode should reach the lock helper"
        message = "permission denied"
        raise common.FileLockError(message, stage="acquire")

    monkeypatch.setattr(config_module_lock, "file_lock", fail_lock)

    with pytest.raises(ModuleFailureError, match="file_lock failed"):
        with common.module_file_lock(module, str(path)):
            pytest.fail("the protected body must not run after lock failure")

    events = _events(module)
    assert events[0]["phase"] == "start", "the start event should come first"
    assert events[-1]["phase"] == "finish", "the finish event should come last"
    finish = events[-1]
    assert finish["outcome"] == "acquire-failed", (
        "the finish event should name the failing stage"
    )
    assert finish["counters"] == {"lock_acquire_failed": 1}, (
        "the failing stage should increment its own bounded counter"
    )
    span = next(event for event in events if event.get("phase") == "span")
    assert span["duration_ms"] == 0, (
        "a failure before the lock opens has no duration to report"
    )
    failure = next(
        event for event in events if event.get("operation") == "file_lock_failed"
    )
    assert "permission denied" in str(failure["error"]), (
        "the failure log should carry the error text"
    )


def test_module_file_lock_reports_an_aborted_transaction(tmp_path: Path) -> None:
    """A body error records an aborted finish event and propagates unchanged."""
    module = RecordingModule()
    body_error = RuntimeError("body failed")

    with pytest.raises(RuntimeError) as raised:
        with common.module_file_lock(module, str(tmp_path / "config.json")):
            raise body_error

    assert raised.value is body_error, "the body error should propagate unchanged"
    finish = _events(module)[-1]
    assert finish["outcome"] == "aborted", (
        "an interrupted transaction should record an aborted outcome"
    )
    assert finish["counters"] == {"lock_aborted": 1}, (
        "an interrupted transaction should increment the aborted counter"
    )


def test_module_file_lock_treats_a_module_exit_as_completion(tmp_path: Path) -> None:
    """A module exit ends the run normally and keeps the report outcome."""
    module = RecordingModule()

    with pytest.raises(SystemExit):
        with common.module_file_lock(module, str(tmp_path / "config.json")):
            raise SystemExit(0)

    finish = _events(module)[-1]
    assert finish["outcome"] == "acquired", (
        "a module exit should record the transaction outcome, not an abort"
    )
    assert isinstance(finish["total_ms"], int), (
        "a module exit should still record the transaction duration"
    )


def test_module_file_lock_keeps_fail_json_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failure response keeps the established message and path."""
    path = tmp_path / "config.json"
    fail_json = mock.Mock(side_effect=ModuleFailureError("failed"))
    module = SimpleNamespace(check_mode=False, log=[].append, fail_json=fail_json)

    def fail_lock(_path: str, *, check_mode: bool, **_kwargs: object) -> None:
        """Raise a controlled low-level lock error."""
        message = "permission denied"
        raise common.FileLockError(message, stage="open")

    monkeypatch.setattr(config_module_lock, "file_lock", fail_lock)

    with pytest.raises(ModuleFailureError):
        with common.module_file_lock(module, str(path)):
            pytest.fail("the protected body must not run after lock failure")

    fail_json.assert_called_once_with(
        msg=f"file_lock failed for {path}: permission denied"
    )
