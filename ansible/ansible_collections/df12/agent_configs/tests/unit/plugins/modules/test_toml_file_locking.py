"""Test advisory locking and lock-avoidance in the TOML structured-file module."""

from __future__ import annotations

import collections.abc as cabc
import contextlib
import fcntl
import os
import threading
import tomllib
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_lock,
    structured_transaction,
)
from ansible_collections.df12.agent_configs.plugins.modules import toml_file
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)


def test_toml_file_waits_for_shared_file_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Block a TOML update until another cooperative reader releases the lock."""
    path = tmp_path / "config.toml"
    path.write_text("[env]\nPATH = '/usr/bin'\n")
    lock_path = path.with_name(f"{path.name}.lock")
    lock_fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
    attempted = threading.Event()

    def write_value() -> dict[str, object]:
        """Run the TOML update in the worker thread."""
        return run_module(
            toml_file,
            {
                "path": str(path),
                "key": "env.SCCACHE_DIR",
                "value": "/home/alice/.cache/sccache",
            },
        )

    original_flock = fcntl.flock

    def observe_exclusive_lock(fd: int, operation: int) -> None:
        """Signal immediately before the worker attempts its exclusive lock."""
        if operation == fcntl.LOCK_EX:
            attempted.set()
        original_flock(fd, operation)

    monkeypatch.setattr(config_lock.fcntl, "flock", observe_exclusive_lock)
    with ThreadPoolExecutor(max_workers=1) as executor:
        fcntl.flock(lock_fd, fcntl.LOCK_SH)
        try:
            future = executor.submit(write_value)
            assert attempted.wait(timeout=5), "TOML update did not attempt its lock"
            assert not wait([future], timeout=0.3).done, (
                "TOML update completed while another process held the shared lock"
            )
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)
        result = future.result(timeout=5)

    assert result["changed"] is True, "TOML update should report a change"
    assert (
        tomllib.loads(path.read_text())["env"]["SCCACHE_DIR"]
        == "/home/alice/.cache/sccache"
    ), "TOML update should persist the value after lock release"


def test_toml_file_plans_and_publishes_under_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The document is read and published only while the lock is held."""
    path = tmp_path / "config.toml"
    path.write_text("[env]\nPATH = '/usr/bin'\n")
    events: list[str] = []

    @contextlib.contextmanager
    def record_lock(_module: object, _path: str) -> cabc.Iterator[None]:
        """Record the lock's lifetime around the transaction's body."""
        events.append("lock-enter")
        try:
            yield None
        finally:
            events.append("lock-exit")

    real_plan = toml_file._plan_change

    def record_plan(*args: object, **kwargs: object) -> object:
        """Record the plan's position, then plan as the module really does."""
        events.append("plan")
        return real_plan(*args, **kwargs)

    monkeypatch.setattr(structured_transaction, "module_file_lock", record_lock)
    monkeypatch.setattr(toml_file, "_plan_change", record_plan)

    result = run_module(
        toml_file,
        {
            "path": str(path),
            "key": "env.SCCACHE_DIR",
            "value": str(tmp_path / "sccache"),
        },
    )

    assert result["changed"] is True, "TOML update should report a change"
    assert events == ["lock-enter", "plan", "lock-exit"], (
        "the plan must read under the lock and publication must finish before "
        "the lock is released"
    )


_RELEASE_FAILURE = "Failed to release advisory lock"


def _refuse_release() -> None:
    """Raise the release failure the release-failure tests observe."""
    error = "simulated release failure"
    raise OSError(error)


def test_toml_file_reports_an_unlock_failure_after_publishing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A published change must not report success when unlocking fails.

    The transaction publishes while it holds the lock, but its result is only
    reported after release. Refusing ``flock(LOCK_UN)`` proves the module fails
    instead of exiting changed under a lock it could not release.
    """
    path = tmp_path / "config.toml"
    path.write_text("[env]\nPATH = '/usr/bin'\n")
    original_flock = config_lock.fcntl.flock

    def flock_or_refuse(fd: int, operation: int) -> None:
        """Pass through acquisition, then refuse the unlock."""
        if operation == fcntl.LOCK_UN:
            _refuse_release()
        original_flock(fd, operation)

    monkeypatch.setattr(config_lock.fcntl, "flock", flock_or_refuse)

    assert_module_fails(
        toml_file,
        {
            "path": str(path),
            "key": "env.SCCACHE_DIR",
            "value": str(tmp_path / "sccache"),
        },
        _RELEASE_FAILURE,
    )
    assert "[env]" in path.read_text(), "the publication should already have landed"


def test_toml_file_reports_a_close_failure_after_publishing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A published change must not report success when closing fails.

    ``_release_lock_descriptor`` unlocks and then closes the descriptor; a
    close failure must fail the module rather than vanish on the exit path.
    """
    path = tmp_path / "config.toml"
    path.write_text("[env]\nPATH = '/usr/bin'\n")
    opened: list[int] = []
    real_open = config_lock._open_lock_file

    def record_open(config_path: Path, *, check_mode: bool) -> int | None:
        """Record the descriptor the real open returned."""
        fd = real_open(config_path, check_mode=check_mode)
        if fd is not None:
            opened.append(fd)
        return fd

    original_close = config_lock.os.close

    def close_or_refuse(fd: int) -> None:
        """Refuse only the lock descriptor's close, passing others through."""
        if opened and fd == opened[0]:
            _refuse_release()
        original_close(fd)

    monkeypatch.setattr(config_lock, "_open_lock_file", record_open)
    monkeypatch.setattr(config_lock.os, "close", close_or_refuse)
    try:
        assert_module_fails(
            toml_file,
            {
                "path": str(path),
                "key": "env.SCCACHE_DIR",
                "value": str(tmp_path / "sccache"),
            },
            _RELEASE_FAILURE,
        )
    finally:
        if opened:
            # The refused close left the descriptor open; release it now.
            original_close(opened[0])
    assert "[env]" in path.read_text(), "the publication should already have landed"


def test_toml_file_absent_missing_file_does_not_create_parent_or_lock(
    tmp_path: Path,
) -> None:
    """An absent-state no-op for a missing file leaves its parent untouched."""
    path = tmp_path / "missing" / "config.toml"

    result = run_module(
        toml_file,
        {"path": str(path), "key": "env.SCCACHE_DIR", "state": "absent"},
    )

    assert result["changed"] is False, "a missing absent-state file is unchanged"
    assert not path.parent.exists(), "an absent-state no-op must not create parents"
    assert not path.with_name("config.toml.lock").exists(), (
        "an absent-state no-op must not leave a sibling lock file"
    )


@pytest.mark.parametrize(
    ("key", "mode", "message"),
    [
        ("env..SCCACHE_DIR", None, "key must not contain empty path components"),
        ("env.SCCACHE_DIR", "not-octal", "mode must be an octal string"),
    ],
)
def test_toml_file_validates_arguments_before_creating_lock(
    tmp_path: Path,
    key: str,
    mode: str | None,
    message: str,
) -> None:
    """Invalid key and mode requests fail without creating sibling lock state."""
    path = tmp_path / "config.toml"
    lock_path = path.with_name(f"{path.name}.lock")

    assert_module_fails(
        toml_file,
        {"path": str(path), "key": key, "value": "value", "mode": mode},
        message,
    )

    assert not lock_path.exists(), "argument errors must precede lock-file creation"
