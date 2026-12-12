"""Robustness tests for unusual lock paths and a failing clock seam."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import typing as typ
from pathlib import Path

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


class FailingClock:
    """Raise on a chosen clock read while returning stable readings.

    The locked transaction reads the clock four times: transaction start, wait
    start, wait end, and transaction end. An unlocked transaction reads it
    twice. Failing at a chosen reading exercises a specific cleanup path.
    """

    def __init__(self, fail_on: int) -> None:
        """Fail the ``fail_on``-th read (1-based)."""
        self._fail_on = fail_on
        self._reads = 0

    def __call__(self) -> float:
        """Return the read number as a float, or raise on the chosen read."""
        self._reads += 1
        if self._reads == self._fail_on:
            message = f"clock failed on read {self._reads}"
            raise RuntimeError(message)
        return float(self._reads)


def _assert_lock_is_free(lock_path: Path) -> None:
    """Fail if another descriptor still holds the lock."""
    fd = os.open(lock_path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


def _failure_message(error: ModuleFailureError) -> str:
    """Return the message a fake module recorded for ``fail_json``."""
    payload = error.args[0]
    assert isinstance(payload, dict), "fail_json should receive a payload mapping"
    return str(payload["msg"])


def _finish_event(module: RecordingModule) -> dict[str, object]:
    """Return the bounded finish event the lock transaction logged."""
    events = [json.loads(line) for line in module.logs]
    return next(event for event in events if event.get("phase") == "finish")


@pytest.mark.parametrize("check_mode", [False, True])
def test_file_lock_refuses_a_fifo_lock_path(tmp_path: Path, check_mode: bool) -> None:
    """A FIFO at the lock path is reported, never waited on."""
    path = tmp_path / "config.json"
    lock_path = path.with_name(f"{path.name}.lock")
    os.mkfifo(lock_path)
    # Normal mode opens for writing, which needs a peer to exist; check mode
    # opens read-only and reaches the regular-file check on its own.
    guard = os.open(lock_path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with pytest.raises(common.FileLockError) as raised:
            with common.file_lock(str(path), check_mode=check_mode):
                pytest.fail("a FIFO must not be accepted as a lock file")
    finally:
        os.close(guard)

    assert raised.value.stage == "open", "the refusal is an open-stage failure"
    assert "not a regular file" in str(raised.value), (
        "the failure should name the substituted lock path"
    )


@pytest.mark.parametrize("fail_on", [2, 3])
def test_file_lock_closes_the_descriptor_when_the_clock_fails(
    tmp_path: Path, fail_on: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing clock after opening never leaks the lock descriptor."""
    path = tmp_path / "config.json"
    lock_path = path.with_name(f"{path.name}.lock")
    opened: list[int] = []
    real_open = config_lock._open_lock_file

    def record_open(config_path: Path, *, check_mode: bool) -> int | None:
        """Record the descriptor the real open returned."""
        fd = real_open(config_path, check_mode=check_mode)
        if fd is not None:
            opened.append(fd)
        return fd

    monkeypatch.setattr(config_lock, "_open_lock_file", record_open)

    with pytest.raises(RuntimeError, match="clock failed"):
        with common.file_lock(str(path), monotonic=FailingClock(fail_on)):
            pytest.fail("the protected body must not run after a clock failure")

    assert len(opened) == 1, "the transaction should have opened one lock file"
    with pytest.raises(OSError, match="Bad file descriptor") as closed:
        os.fstat(opened[0])
    assert closed.value.errno == errno.EBADF, (
        "the failed transaction must close its lock descriptor"
    )
    _assert_lock_is_free(lock_path)


def test_file_lock_closes_the_descriptor_when_the_wait_observer_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing contention observer never leaks the contending descriptor."""
    path = tmp_path / "config.json"
    lock_path = path.with_name(f"{path.name}.lock")
    lock_fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
    opened: list[int] = []
    real_open = config_lock._open_lock_file

    def record_open(config_path: Path, *, check_mode: bool) -> int | None:
        """Record the descriptor the real open returned."""
        fd = real_open(config_path, check_mode=check_mode)
        if fd is not None:
            opened.append(fd)
        return fd

    def fail_on_wait() -> None:
        """Fail where a contended acquisition would start blocking."""
        message = "observer failed"
        raise RuntimeError(message)

    monkeypatch.setattr(config_lock, "_open_lock_file", record_open)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        with pytest.raises(RuntimeError, match="observer failed"):
            with common.file_lock(str(path), on_wait=fail_on_wait):
                pytest.fail("a contended body must not run when the observer fails")
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)

    assert len(opened) == 1, "the transaction should have opened one lock file"
    with pytest.raises(OSError, match="Bad file descriptor") as closed:
        os.fstat(opened[0])
    assert closed.value.errno == errno.EBADF, (
        "a failed contending acquisition must close its lock descriptor"
    )
    _assert_lock_is_free(lock_path)


def test_file_lock_preserves_the_body_error_when_final_timing_fails(
    tmp_path: Path,
) -> None:
    """The transaction error survives a failing final clock read."""
    body_error = ValueError("body failed")

    with pytest.raises(type(body_error)) as raised:
        with common.file_lock(str(tmp_path / "config.json"), monotonic=FailingClock(4)):
            raise body_error

    assert raised.value is body_error, "the body error should propagate unchanged"


def test_unlocked_transaction_preserves_the_body_error_when_timing_fails(
    tmp_path: Path,
) -> None:
    """Check mode without a lock file keeps its body error if the clock fails."""
    body_error = ValueError("body failed")

    with pytest.raises(type(body_error)) as raised:
        with common.file_lock(
            str(tmp_path / "missing" / "config.json"),
            check_mode=True,
            monotonic=FailingClock(2),
        ):
            raise body_error

    assert raised.value is body_error, "the body error should propagate unchanged"


def _raise_system_exit(
    _path: str, *, check_mode: bool, **_kwargs: object
) -> typ.NoReturn:
    """Stand in for a lock acquisition interrupted before a report exists."""
    assert check_mode is False, "normal mode should reach the lock helper"
    raise SystemExit(0)


def test_module_file_lock_records_an_interrupted_acquisition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An interruption before a report exists is logged as aborted."""
    module = RecordingModule()
    monkeypatch.setattr(config_module_lock, "file_lock", _raise_system_exit)

    with pytest.raises(SystemExit):
        with common.module_file_lock(module, str(tmp_path / "config.json")):
            pytest.fail("the protected body must not run after an interruption")

    events = [json.loads(line) for line in module.logs]
    finish = next(event for event in events if event.get("phase") == "finish")
    assert finish["outcome"] == "aborted", "an interrupted acquisition is aborted"
    assert "wait_ms" not in finish, "no report means no timing fields"


@pytest.mark.parametrize("fail_on", [2, 3])
def test_module_file_lock_reports_a_clock_failure_through_the_module(
    tmp_path: Path, fail_on: int
) -> None:
    """A clock fault while entering the lock ends the run as a module failure."""
    path = tmp_path / "config.json"
    lock_path = path.with_name(f"{path.name}.lock")
    module = RecordingModule()

    with pytest.raises(ModuleFailureError) as raised:
        with common.module_file_lock(
            module,
            str(path),
            runtime=config_module_lock.LockRuntime(monotonic=FailingClock(fail_on)),
        ):
            pytest.fail("the protected body must not run after a clock failure")

    message = _failure_message(raised.value)
    assert "file_lock failed" in message, "the failure should name the lock operation"
    assert "clock failed" in message, "the failure should carry the clock's own message"
    _assert_lock_is_free(lock_path)
    assert _finish_event(module)["outcome"] == "aborted", (
        "a transaction that never started is aborted"
    )


def test_module_file_lock_reports_a_clock_failure_before_opening_the_lock(
    tmp_path: Path,
) -> None:
    """A clock fault before the lock is opened still ends the run cleanly."""
    path = tmp_path / "config.json"
    module = RecordingModule()

    with pytest.raises(ModuleFailureError) as raised:
        with common.module_file_lock(
            module,
            str(path),
            runtime=config_module_lock.LockRuntime(monotonic=FailingClock(1)),
        ):
            pytest.fail("the protected body must not run after a clock failure")

    assert "clock failed" in _failure_message(raised.value), (
        "the failure should carry the clock's own message"
    )
    assert not path.with_name("config.json.lock").exists(), (
        "a failure before the open must not create lock-file state"
    )


def test_module_file_lock_keeps_a_body_error_outside_the_failure_boundary(
    tmp_path: Path,
) -> None:
    """A fault in the protected transaction must propagate unchanged."""
    module = RecordingModule()
    body_error = RuntimeError("body failed")

    with pytest.raises(RuntimeError) as raised:
        with common.module_file_lock(module, str(tmp_path / "config.json")):
            raise body_error

    assert raised.value is body_error, "the body error should propagate unchanged"
