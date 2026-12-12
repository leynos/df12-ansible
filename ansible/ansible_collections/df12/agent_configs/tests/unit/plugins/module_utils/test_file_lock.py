"""Tests for advisory locking of configuration-file transactions."""

from __future__ import annotations

import errno
import fcntl
import os
import stat
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_lock,
)


def _stub_regular_lock_stat(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make a stubbed descriptor look like an open regular lock file.

    Tests that replace ``os.open`` with a constant descriptor cannot be
    ``fstat``-ed for real, and the constant may even name a descriptor pytest
    happens to hold, so the regular-file check is stubbed alongside the open.
    """
    monkeypatch.setattr(
        config_lock.os,
        "fstat",
        lambda _fd: os.stat_result((stat.S_IFREG | 0o600, 0, 0, 0, 0, 0, 0, 0, 0, 0)),
    )


def test_file_lock_check_mode_leaves_missing_parent_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check mode leaves a missing parent and sibling lock alone."""
    path = tmp_path / "missing" / "config.json"
    lock_calls: list[tuple[int, int]] = []
    monkeypatch.setattr(
        config_lock.fcntl,
        "flock",
        lambda fd, operation: lock_calls.append((fd, operation)),
    )

    with common.file_lock(str(path), check_mode=True):
        assert not path.parent.exists(), "check mode should not create parent dirs"

    assert not path.with_name("config.json.lock").exists(), (
        "check mode should not create a lock file without its parent"
    )
    assert not lock_calls, "check mode has no sibling lock to acquire"


def test_file_lock_check_mode_opens_read_only_and_releases_before_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing check-mode lock is acquired and released normally."""
    path = tmp_path / "config.json"
    lock_path = path.with_name(f"{path.name}.lock")
    lock_path.touch()
    original_open = os.open
    original_flock = fcntl.flock
    original_close = os.close
    opened: list[tuple[str, int, int | None]] = []
    events: list[tuple[str, int]] = []

    def observe_open(
        file_path: str | os.PathLike[str], flags: int, mode: int = 0o777
    ) -> int:
        """Record open arguments while creating the real descriptor."""
        descriptor = original_open(file_path, flags, mode)
        opened.append((
            os.fspath(file_path),
            flags,
            mode if flags & os.O_CREAT else None,
        ))
        return descriptor

    def observe_flock(fd: int, operation: int) -> None:
        """Record lock operations before applying them to the real descriptor."""
        events.append(("flock", operation))
        original_flock(fd, operation)

    def observe_close(fd: int) -> None:
        """Record descriptor closure before closing the real descriptor."""
        events.append(("close", fd))
        original_close(fd)

    monkeypatch.setattr(config_lock.os, "open", observe_open)
    monkeypatch.setattr(config_lock.fcntl, "flock", observe_flock)
    monkeypatch.setattr(config_lock.os, "close", observe_close)

    with common.file_lock(str(path), check_mode=True):
        assert opened == [(str(lock_path), os.O_RDONLY | os.O_NONBLOCK, None)], (
            f"check mode should open the existing lock read-only: {opened!r}"
        )

    assert [event[0] for event in events] == ["flock", "flock", "close"], (
        "the descriptor should be unlocked before it is closed"
    )
    assert events[0][1] == fcntl.LOCK_EX | fcntl.LOCK_NB, (
        "the lock should be probed exclusively without blocking"
    )
    assert events[1][1] == fcntl.LOCK_UN, "the lock should be released before close"


def test_file_lock_creates_sibling_lock_with_private_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Normal mode creates parent directories and requests mode 0o600."""
    path = tmp_path / "nested" / "config.json"
    lock_path = path.with_name(f"{path.name}.lock")
    original_open = os.open
    opened: list[tuple[str, int, int]] = []

    def observe_open(
        file_path: str | os.PathLike[str], flags: int, mode: int = 0o777
    ) -> int:
        """Record the requested creation flags and mode."""
        opened.append((os.fspath(file_path), flags, mode))
        return original_open(file_path, flags, mode)

    monkeypatch.setattr(config_lock.os, "open", observe_open)
    with common.file_lock(str(path)):
        assert lock_path.exists(), "normal mode should create its sibling lock"

    # ``O_NONBLOCK`` keeps a substituted FIFO from blocking the open before the
    # regular-file check can reject it.
    assert opened == [
        (str(lock_path), os.O_WRONLY | os.O_CREAT | os.O_NONBLOCK, 0o600)
    ], f"normal mode should create a private sibling lock: {opened!r}"
    assert lock_path.stat().st_mode & 0o777 == 0o600, "lock mode should be private"


def test_file_lock_accepts_descriptor_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Descriptor zero remains a valid lock descriptor."""
    path = tmp_path / "config.json"
    lock_calls: list[tuple[int, int]] = []
    closed: list[int] = []
    monkeypatch.setattr(config_lock.os, "open", lambda *_args: 0)
    _stub_regular_lock_stat(monkeypatch)
    monkeypatch.setattr(
        config_lock.fcntl,
        "flock",
        lambda fd, operation: lock_calls.append((fd, operation)),
    )
    monkeypatch.setattr(config_lock.os, "close", closed.append)

    with common.file_lock(str(path)):
        pass

    assert lock_calls == [
        (0, fcntl.LOCK_EX | fcntl.LOCK_NB),
        (0, fcntl.LOCK_UN),
    ], f"descriptor zero should be acquired and released: {lock_calls!r}"
    assert closed == [0], f"descriptor zero should be closed: {closed!r}"


def test_file_lock_reports_contention_from_the_non_blocking_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A probe that finds the lock held blocks and reports contention."""
    lock_calls: list[int] = []
    monkeypatch.setattr(config_lock.os, "open", lambda *_args: 42)
    _stub_regular_lock_stat(monkeypatch)
    monkeypatch.setattr(config_lock.os, "close", lambda _fd: None)

    def contend(fd: int, operation: int) -> None:
        """Reject the probe, then allow the blocking acquisition to proceed."""
        lock_calls.append(operation)
        if operation == fcntl.LOCK_EX | fcntl.LOCK_NB:
            raise BlockingIOError(errno.EWOULDBLOCK, "held elsewhere")

    monkeypatch.setattr(config_lock.fcntl, "flock", contend)

    with common.file_lock(str(tmp_path / "config.json")) as report:
        pass

    assert report.outcome == "contended", "a held lock should report contention"
    assert lock_calls == [
        fcntl.LOCK_EX | fcntl.LOCK_NB,
        fcntl.LOCK_EX,
        fcntl.LOCK_UN,
    ], f"the probe should precede the blocking acquisition: {lock_calls!r}"


@pytest.mark.parametrize(
    ("check_mode", "message"),
    [
        (True, "Failed to open advisory lock"),
        (False, "Failed to create advisory lock"),
    ],
)
def test_file_lock_reports_open_errors_with_cause(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    check_mode: bool,
    message: str,
) -> None:
    """Lock-file open failures retain their actionable message and cause."""
    cause = PermissionError(errno.EACCES, "denied")

    def fail_open(*_args: object) -> int:
        """Raise the controlled filesystem error."""
        raise cause

    monkeypatch.setattr(config_lock.os, "open", fail_open)
    with pytest.raises(common.FileLockError, match=message) as raised:
        with common.file_lock(str(tmp_path / "config.json"), check_mode=check_mode):
            pass

    assert raised.value.__cause__ is cause, "the original open error should be chained"


def test_file_lock_reports_acquisition_error_and_closes_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An exclusive-lock failure is chained and its descriptor is closed."""
    cause = OSError(errno.EIO, "lock failed")
    closed: list[int] = []
    monkeypatch.setattr(config_lock.os, "open", lambda *_args: 42)
    _stub_regular_lock_stat(monkeypatch)
    monkeypatch.setattr(
        config_lock.fcntl, "flock", lambda *_args: (_ for _ in ()).throw(cause)
    )
    monkeypatch.setattr(config_lock.os, "close", closed.append)

    with pytest.raises(
        common.FileLockError, match="Failed to acquire advisory lock"
    ) as raised:
        with common.file_lock(str(tmp_path / "config.json")):
            pass

    assert raised.value.__cause__ is cause, "the acquisition error should be chained"
    assert closed == [42], f"failed acquisition should close its descriptor: {closed!r}"


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt(), SystemExit(7)])
def test_file_lock_closes_descriptor_when_acquisition_is_interrupted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    interrupt: BaseException,
) -> None:
    """Interruptions during flock close the descriptor and preserve the error."""
    closed: list[int] = []
    monkeypatch.setattr(config_lock.os, "open", lambda *_args: 42)
    _stub_regular_lock_stat(monkeypatch)
    monkeypatch.setattr(
        config_lock.fcntl,
        "flock",
        lambda *_args: (_ for _ in ()).throw(interrupt),
    )
    monkeypatch.setattr(config_lock.os, "close", closed.append)

    with pytest.raises(type(interrupt)) as raised:
        with common.file_lock(str(tmp_path / "config.json")):
            pass

    assert raised.value is interrupt, "the original interruption should propagate"
    assert closed == [42], (
        f"interrupted acquisition should close descriptor: {closed!r}"
    )


def test_file_lock_acquisition_close_error_stays_structured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A close error does not hide the structured acquisition failure."""
    lock_error = OSError(errno.EIO, "lock failed")
    close_error = OSError(errno.EBADF, "close failed")
    monkeypatch.setattr(config_lock.os, "open", lambda *_args: 42)
    _stub_regular_lock_stat(monkeypatch)
    monkeypatch.setattr(
        config_lock.fcntl,
        "flock",
        lambda *_args: (_ for _ in ()).throw(lock_error),
    )
    monkeypatch.setattr(
        config_lock.os, "close", lambda _fd: (_ for _ in ()).throw(close_error)
    )

    with pytest.raises(
        common.FileLockError, match=r"Failed to acquire advisory lock.*close failed"
    ) as raised:
        with common.file_lock(str(tmp_path / "config.json")):
            pass

    assert raised.value.__cause__ is lock_error, "acquisition should remain the cause"


def test_file_lock_unlock_failure_still_closes_and_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unlock failure still closes the descriptor and becomes FileLockError."""
    unlock_error = OSError(errno.EIO, "unlock failed")
    lock_calls: list[int] = []
    closed: list[int] = []
    monkeypatch.setattr(config_lock.os, "open", lambda *_args: 42)
    _stub_regular_lock_stat(monkeypatch)

    def fail_unlock(fd: int, operation: int) -> None:
        """Allow acquisition and fail only during unlock."""
        lock_calls.append(operation)
        if operation == fcntl.LOCK_UN:
            raise unlock_error

    monkeypatch.setattr(config_lock.fcntl, "flock", fail_unlock)
    monkeypatch.setattr(config_lock.os, "close", closed.append)

    with pytest.raises(
        common.FileLockError, match="Failed to release advisory lock"
    ) as raised:
        with common.file_lock(str(tmp_path / "config.json")):
            pass

    assert raised.value.__cause__ is unlock_error, (
        "the unlock failure should be chained"
    )
    assert lock_calls == [fcntl.LOCK_EX | fcntl.LOCK_NB, fcntl.LOCK_UN], (
        f"the lock should be acquired and released: {lock_calls!r}"
    )
    assert closed == [42], (
        f"unlock failure should still close the descriptor: {closed!r}"
    )


def test_file_lock_close_failure_after_success_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A descriptor close failure after a successful body is reported."""
    close_error = OSError(errno.EBADF, "close failed")
    lock_calls: list[int] = []
    monkeypatch.setattr(config_lock.os, "open", lambda *_args: 42)
    _stub_regular_lock_stat(monkeypatch)
    monkeypatch.setattr(
        config_lock.fcntl,
        "flock",
        lambda _fd, operation: lock_calls.append(operation),
    )
    monkeypatch.setattr(
        config_lock.os, "close", lambda _fd: (_ for _ in ()).throw(close_error)
    )

    with pytest.raises(
        common.FileLockError, match="Failed to release advisory lock"
    ) as raised:
        with common.file_lock(str(tmp_path / "config.json")):
            pass

    assert raised.value.__cause__ is close_error, "the close failure should be chained"
    assert lock_calls == [fcntl.LOCK_EX | fcntl.LOCK_NB, fcntl.LOCK_UN], (
        f"the lock should be acquired and released before close: {lock_calls!r}"
    )


@pytest.mark.parametrize("body_error", [RuntimeError("body failed"), SystemExit(7)])
def test_file_lock_preserves_body_error_when_cleanup_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    body_error: BaseException,
) -> None:
    """Cleanup errors do not replace exceptions raised by the transaction."""
    closed: list[int] = []
    monkeypatch.setattr(config_lock.os, "open", lambda *_args: 42)
    _stub_regular_lock_stat(monkeypatch)

    def fail_unlock(_fd: int, operation: int) -> None:
        """Fail cleanup while allowing the initial exclusive acquisition."""
        if operation == fcntl.LOCK_UN:
            raise OSError(errno.EIO, "unlock failed")

    monkeypatch.setattr(config_lock.fcntl, "flock", fail_unlock)
    monkeypatch.setattr(config_lock.os, "close", closed.append)

    with pytest.raises(type(body_error)) as raised:
        with common.file_lock(str(tmp_path / "config.json")):
            raise body_error

    assert raised.value is body_error, "cleanup should preserve the transaction error"
    assert closed == [42], f"cleanup should close the descriptor: {closed!r}"
