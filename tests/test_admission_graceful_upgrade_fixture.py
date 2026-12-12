"""Unit contracts for the admission scenario's live-upgrade observations."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import types
from pathlib import Path

import pytest
from conftest import REPO_ROOT

FIXTURE_FILES = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/buildlimits/roles/admission/molecule/rocky10/files"
)
DRIVER = FIXTURE_FILES / "graceful_upgrade.py"


@pytest.fixture(name="driver")
def driver_fixture(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Load the real driver with its scenario siblings importable."""
    monkeypatch.syspath_prepend(str(FIXTURE_FILES))
    # The historical managed-host pin supplies this package only in Molecule.
    status_client = types.ModuleType("buildlimits.status_client")
    status_client.__dict__["StatusQueryError"] = type(
        "StatusQueryError", (Exception,), {}
    )
    status_client.__dict__["query"] = lambda: {}
    monkeypatch.setitem(sys.modules, "buildlimits", types.ModuleType("buildlimits"))
    monkeypatch.setitem(sys.modules, "buildlimits.status_client", status_client)
    spec = importlib.util.spec_from_file_location("graceful_upgrade_under_test", DRIVER)
    assert spec is not None and spec.loader is not None, f"cannot load {DRIVER}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ready_document_is_invisible_until_complete(
    driver: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A reader cannot consume the final path during a partial write."""
    ready = tmp_path / "ready.json"
    monkeypatch.setattr(
        driver,
        "status",
        lambda: {"held": 1, "queued": [{"id": "second"}]},
    )

    def observe_partial_write(
        path: Path, data: str, *, encoding: str | None = None
    ) -> int:
        """Pause after the first byte to probe the published path."""
        with path.open("w", encoding=encoding) as stream:
            stream.write(data[:1])
            stream.flush()
            assert not ready.exists(), "partial readiness became visible"
            stream.write(data[1:])
        return len(data)

    monkeypatch.setattr(Path, "write_text", observe_partial_write)
    result = driver._require_work_before_restart(tmp_path)

    assert result == {"held_before": 1, "queued_before": 1}, result
    assert ready.read_text(encoding="utf-8") == (
        '{"held_before": 1, "queued_before": 1}'
    ), "published readiness differs from the complete evidence"


@pytest.mark.parametrize(
    ("state", "expected"),
    [("active", False), ("deactivating", True)],
)
def test_successful_systemd_state_is_observed(
    driver: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    expected: bool,
) -> None:
    """Release is permitted only after successful deactivation evidence."""
    monkeypatch.setattr(
        driver.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, state, ""),
    )
    assert driver._supervisor_is_stopping() is expected, state


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (
            subprocess.CompletedProcess([], 5, "", "unit unavailable"),
            "unit unavailable",
        ),
        (subprocess.CompletedProcess([], 0, "", ""), "empty ActiveState"),
        (subprocess.TimeoutExpired("systemctl", 10), "timed out"),
        (FileNotFoundError("systemctl missing"), "systemctl missing"),
    ],
)
def test_systemd_read_failure_is_not_a_false_state(
    driver: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    failure: subprocess.CompletedProcess[str] | Exception,
    expected: str,
) -> None:
    """A failed probe reports its cause rather than polling as active."""

    def failed_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        """Return a failed command or raise an operating-system failure."""
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(driver.subprocess, "run", failed_run)
    with pytest.raises(driver.RecoveryError, match=expected):
        driver._supervisor_is_stopping()


def test_failed_read_escapes_waiter_without_retry(
    driver: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The existing waiter propagates a failed read on its first probe."""
    calls = 0

    def failed_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        """Count the failed systemd observation."""
        nonlocal calls
        calls += 1
        return subprocess.CompletedProcess([], 1, "", "probe failed")

    monkeypatch.setattr(driver.subprocess, "run", failed_run)
    with pytest.raises(driver.RecoveryError, match="probe failed"):
        driver.wait_for(driver._supervisor_is_stopping, timeout=0.1)
    assert calls == 1, "the failed read was polled again"


def test_failed_read_cleans_up_without_releasing_held_build(
    driver: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A read error leaves the jobserver held and reaps both build processes."""
    first, second = object(), object()
    builds = iter((first, second))
    stopped: list[object] = []
    released: list[bytes] = []
    monkeypatch.setattr(driver, "start", lambda *args: next(builds))
    monkeypatch.setattr(driver, "stop", stopped.append)
    monkeypatch.setattr(driver, "_require_waited_build", lambda *args: None)
    monkeypatch.setattr(driver, "_require_single_held_slot", lambda *args: None)
    monkeypatch.setattr(driver, "await_queued", lambda *args: None)
    monkeypatch.setattr(
        driver, "_require_work_before_restart", lambda *args: {"held_before": 1}
    )
    monkeypatch.setattr(
        driver.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess([], 1, "", "probe failed"),
    )

    def record_release(_fd: int, data: bytes) -> int:
        """Expose any premature release of the held build."""
        released.append(data)
        return len(data)

    with monkeypatch.context() as probe:
        probe.setattr(driver.os, "write", record_release)
        with pytest.raises(driver.RecoveryError, match="probe failed"):
            driver._exercise("unused-adapter", tmp_path)
    assert not released, "the held build was released without state evidence"
    assert stopped == [first, second], "the failed exercise leaked a build"
