"""Characterise the real install and trust paths of ``bun_global`` present state.

``test_packaging_modules.py`` covers check mode, the no-op path and the trust
paths that skip an install. These tests pin the remaining executed paths: a
successful install, a failed install, an install followed by trust, and a trust
failure that is not Bun's idempotent zero-script result. They exist so the
``ensure_present`` flow can be restructured without changing what a playbook
observes, including the order of the Bun commands.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import bun_common
from ansible_collections.df12.packaging.plugins.modules import bun_global
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
    run_module,
    set_module_args,
)

BUN = "/usr/bin/bun"
INSTALL_CMD = [BUN, "install", "-g", "tool@1.2.3"]
TRUST_CMD = [BUN, "pm", "trust", "tool"]


class _BunRecorder:
    """Stand-in for ``run`` that replays canned results and records each call."""

    def __init__(self, results: list[tuple[int, str, str]]) -> None:
        """Queue the ``(rc, stdout, stderr)`` results to return in order."""
        self._results = list(results)
        self.calls: list[dict[str, typ.Any]] = []

    def __call__(
        self,
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Record the invocation and return the next queued result."""
        self.calls.append({"cmd": cmd, "env": env, "cwd": cwd})
        return self._results.pop(0)


def _patch_bun(
    monkeypatch: pytest.MonkeyPatch,
    recorder: _BunRecorder,
    versions: list[str | None],
) -> None:
    """Patch binary resolution, installed-version reads and command execution."""
    remaining = list(versions)
    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: BUN)
    monkeypatch.setattr(
        bun_common, "read_installed_version", lambda path: remaining.pop(0)
    )
    monkeypatch.setattr(bun_common, "run", recorder)


def _params(tmp_path: Path, **extra: object) -> dict[str, object]:
    """Return module arguments for ``tool@1.2.3`` rooted in ``tmp_path``."""
    return {
        "name": "tool",
        "version": "1.2.3",
        "global_dir": str(tmp_path / "global"),
        "global_bin_dir": str(tmp_path / "bin"),
        **extra,
    }


def _fail_payload(args: dict[str, object]) -> dict[str, object]:
    """Run the module expecting ``fail_json`` and return its payload."""
    set_module_args(args)
    with pytest.raises(AnsibleFailJsonError) as exc:
        bun_global.main()
    return exc.value.args[0]


def test_install_runs_bun_and_reports_the_installed_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing package is installed and the result reports before and after."""
    recorder = _BunRecorder([(0, "installed", "warn")])
    _patch_bun(monkeypatch, recorder, [None, "1.2.3"])
    result = run_module(bun_global, _params(tmp_path))
    assert_equal(
        result,
        {
            "changed": True,
            "name": "tool",
            "state": "present",
            "previous_version": None,
            "installed_version": "1.2.3",
            "target": "tool@1.2.3",
            "global_dir": str(tmp_path / "global"),
            "global_bin_dir": str(tmp_path / "bin"),
            "cmd": INSTALL_CMD,
            "stdout": "installed",
            "stderr": "warn",
        },
        "bun_global should report an install without trust keys",
    )
    assert_equal(
        [call["cmd"] for call in recorder.calls],
        [INSTALL_CMD],
        "bun_global should run only the install command",
    )
    assert_equal(
        recorder.calls[0]["env"]["BUN_INSTALL_GLOBAL_DIR"],
        str(tmp_path / "global"),
        "bun_global should install into the resolved global directory",
    )


def test_install_failure_reports_the_command_and_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-zero install exit fails the module with the Bun diagnostics."""
    recorder = _BunRecorder([(2, "out", "boom")])
    _patch_bun(monkeypatch, recorder, [None])
    payload = _fail_payload(_params(tmp_path))
    assert_equal(
        payload,
        {
            "failed": True,
            "msg": "Failed to install Bun global package tool",
            "rc": 2,
            "stdout": "out",
            "stderr": "boom",
            "cmd": INSTALL_CMD,
        },
        "bun_global should surface the failed install",
    )


def test_install_then_trust_runs_in_order_and_reports_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Install runs before trust, and the result carries both command reports."""
    recorder = _BunRecorder([(0, "installed", ""), (0, "trusted", "")])
    _patch_bun(monkeypatch, recorder, [None, "1.2.3"])
    result = run_module(bun_global, _params(tmp_path, trust_postinstall=True))
    assert_equal(
        [call["cmd"] for call in recorder.calls],
        [INSTALL_CMD, TRUST_CMD],
        "bun_global should install before it trusts",
    )
    assert_equal(
        recorder.calls[1]["cwd"],
        str(tmp_path / "global"),
        "bun_global should trust from the global directory",
    )
    assert_equal(
        {
            key: result[key]
            for key in ("cmd", "stdout", "trust_cmd", "trust_stdout", "trust_stderr")
        },
        {
            "cmd": INSTALL_CMD,
            "stdout": "installed",
            "trust_cmd": TRUST_CMD,
            "trust_stdout": "trusted",
            "trust_stderr": "",
        },
        "bun_global should report the install and the trust command",
    )


def test_trust_failure_fails_unless_the_result_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A trust failure other than Bun's zero-script result fails the module."""
    recorder = _BunRecorder([(0, "installed", ""), (3, "t-out", "t-err")])
    _patch_bun(monkeypatch, recorder, [None])
    payload = _fail_payload(_params(tmp_path, trust_postinstall=True))
    assert_equal(
        payload,
        {
            "failed": True,
            "msg": "Failed to trust Bun post-install scripts for package tool",
            "rc": 3,
            "stdout": "t-out",
            "stderr": "t-err",
            "cmd": TRUST_CMD,
        },
        "bun_global should surface the failed trust",
    )
