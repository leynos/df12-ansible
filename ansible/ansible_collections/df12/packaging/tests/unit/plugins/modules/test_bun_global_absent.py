"""Characterise the module entry point for Bun global package removal."""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible_collections.df12.packaging.plugins.modules import bun_global
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    run_module,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_bun_global_present import (
    BUN,
    _BunRecorder,
    _fail_payload,
    _params,
    _patch_bun,
)

if typ.TYPE_CHECKING:
    import pytest


REMOVE_CMD = [BUN, "remove", "-g", "tool"]


def test_absent_package_is_an_idempotent_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An already-absent package exits unchanged without invoking Bun."""
    recorder = _BunRecorder([])
    _patch_bun(monkeypatch, recorder, [None])
    global_dir = str(tmp_path / "global")
    global_bin_dir = str(tmp_path / "bin")

    result = run_module(
        bun_global,
        _params(
            tmp_path,
            state="absent",
            global_dir=global_dir,
            global_bin_dir=global_bin_dir,
        ),
    )

    assert_equal(
        result,
        {
            "changed": False,
            "name": "tool",
            "state": "absent",
            "global_dir": global_dir,
            "global_bin_dir": global_bin_dir,
        },
        "bun_global should report an absent package without changing it",
    )
    assert_equal(recorder.calls, [], "bun_global should not run Bun for a no-op")


def test_check_mode_plans_removal_without_running_bun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check mode reports the removal command but does not execute it."""
    recorder = _BunRecorder([])
    _patch_bun(monkeypatch, recorder, ["1.2.3"])
    global_dir = str(tmp_path / "global")
    global_bin_dir = str(tmp_path / "bin")

    result = run_module(
        bun_global,
        _params(
            tmp_path,
            state="absent",
            global_dir=global_dir,
            global_bin_dir=global_bin_dir,
            _ansible_check_mode=True,
        ),
    )

    assert_equal(
        result,
        {
            "changed": True,
            "name": "tool",
            "state": "absent",
            "global_dir": global_dir,
            "global_bin_dir": global_bin_dir,
            "cmd": REMOVE_CMD,
        },
        "bun_global should report the planned removal in check mode",
    )
    assert_equal(recorder.calls, [], "check mode must not invoke Bun")


def test_successful_removal_reports_version_and_resolved_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removal returns the prior version, diagnostics, and effective paths."""
    monkeypatch.setenv("PATH", "/usr/bin")
    recorder = _BunRecorder([(0, "removed", "warning")])
    _patch_bun(monkeypatch, recorder, ["1.2.3"])
    global_dir = str(tmp_path / "global")
    global_bin_dir = str(tmp_path / "bin")

    result = run_module(
        bun_global,
        _params(
            tmp_path,
            state="absent",
            global_dir=global_dir,
            global_bin_dir=global_bin_dir,
        ),
    )

    assert_equal(
        result,
        {
            "changed": True,
            "name": "tool",
            "state": "absent",
            "previous_version": "1.2.3",
            "global_dir": global_dir,
            "global_bin_dir": global_bin_dir,
            "cmd": REMOVE_CMD,
            "stdout": "removed",
            "stderr": "warning",
        },
        "bun_global should report successful removal details",
    )
    assert_equal(
        [call["cmd"] for call in recorder.calls],
        [REMOVE_CMD],
        "bun_global should execute one removal command",
    )
    assert_equal(
        recorder.calls[0]["env"],
        {
            "BUN_INSTALL_GLOBAL_DIR": global_dir,
            "BUN_INSTALL_BIN": global_bin_dir,
            "PATH": f"{global_bin_dir}:/usr/bin",
        },
        "bun_global should invoke Bun with the resolved installation paths",
    )


def test_failed_removal_reports_diagnostics_and_resolved_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed removal preserves Bun's exit code, output, command, and paths."""
    monkeypatch.setenv("PATH", "/usr/bin")
    recorder = _BunRecorder([(2, "out", "permission denied")])
    _patch_bun(monkeypatch, recorder, ["1.2.3"])
    global_dir = str(tmp_path / "global")
    global_bin_dir = str(tmp_path / "bin")

    payload = _fail_payload(
        _params(
            tmp_path,
            state="absent",
            global_dir=global_dir,
            global_bin_dir=global_bin_dir,
        )
    )

    assert_equal(
        payload,
        {
            "failed": True,
            "msg": "Failed to remove Bun global package tool",
            "rc": 2,
            "stdout": "out",
            "stderr": "permission denied",
            "cmd": REMOVE_CMD,
        },
        "bun_global should surface the failed removal diagnostics",
    )
    assert_equal(
        [call["cmd"] for call in recorder.calls],
        [REMOVE_CMD],
        "bun_global should attempt one removal command",
    )
    assert_equal(
        recorder.calls[0]["env"],
        {
            "BUN_INSTALL_GLOBAL_DIR": global_dir,
            "BUN_INSTALL_BIN": global_bin_dir,
            "PATH": f"{global_bin_dir}:/usr/bin",
        },
        "bun_global should invoke Bun with the resolved installation paths",
    )
