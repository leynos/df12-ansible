"""Test Bun global package planning and execution behaviour."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import bun_global
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    assert_is,
    run_module,
)
from ansible_collections.df12.packaging.plugins.module_utils import bun_common


def _patch_missing_package_check_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make check-mode tests fail if they attempt to execute Bun."""
    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: None)

    def fail_if_run(
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Reject command execution from a check-mode test."""
        pytest.fail("check mode must not run bun")

    monkeypatch.setattr(bun_common, "run", fail_if_run)


def test_bun_global_check_mode_installs_missing_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify check mode reports a versioned install without running Bun."""
    _patch_missing_package_check_mode(monkeypatch)

    result = run_module(
        bun_global,
        {
            "_ansible_check_mode": True,
            "name": "@scope/tool",
            "version": "1.2.3",
            "global_dir": str(tmp_path / "global"),
            "global_bin_dir": str(tmp_path / "bin"),
            "ignore_scripts": True,
        },
    )

    assert_is(result["changed"], True, "bun_global should report changed in check mode")
    assert_equal(
        result["target"],
        "@scope/tool@1.2.3",
        "bun_global should build versioned target",
    )
    assert_equal(
        result["cmd"],
        ["/usr/bin/bun", "install", "-g", "--ignore-scripts", "@scope/tool@1.2.3"],
        "bun_global should build install command with ignore scripts",
    )


def test_bun_global_check_mode_installs_explicit_spec(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify check mode installs from an explicit spec when one is given."""
    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: None)
    monkeypatch.setattr(
        bun_common,
        "run",
        lambda module, cmd, env=None: pytest.fail("check mode must not run bun"),
    )

    result = run_module(
        bun_global,
        {
            "_ansible_check_mode": True,
            "name": "css-view",
            "spec": "git+https://github.com/leynos/css-view#26b79e8ab739b7a8bcd80341ae7fc2d18600ce85",
            "global_dir": str(tmp_path / "global"),
            "global_bin_dir": str(tmp_path / "bin"),
        },
    )

    assert_equal(
        result["target"],
        "git+https://github.com/leynos/css-view#26b79e8ab739b7a8bcd80341ae7fc2d18600ce85",
        "bun_global should use explicit install specs as the target",
    )
    assert_equal(
        result["cmd"],
        [
            "/usr/bin/bun",
            "install",
            "-g",
            "git+https://github.com/leynos/css-view#26b79e8ab739b7a8bcd80341ae7fc2d18600ce85",
        ],
        "bun_global should install from the explicit spec",
    )


def test_bun_global_check_mode_trusts_missing_package(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify check mode reports both install and trust commands."""
    _patch_missing_package_check_mode(monkeypatch)

    result = run_module(
        bun_global,
        {
            "_ansible_check_mode": True,
            "name": "@ataraxy-labs/sem",
            "global_dir": str(tmp_path / "global"),
            "global_bin_dir": str(tmp_path / "bin"),
            "trust_postinstall": True,
        },
    )

    assert_is(
        result["changed"], True, "bun_global should report trusted install change"
    )
    assert_equal(
        result["cmd"],
        ["/usr/bin/bun", "install", "-g", "@ataraxy-labs/sem"],
        "bun_global should build sem install command",
    )
    assert_equal(
        result["trust_cmd"],
        ["/usr/bin/bun", "pm", "trust", "@ataraxy-labs/sem"],
        "bun_global should build sem trust command",
    )


def test_bun_global_install_passes_resolved_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify installs run with the resolved Bun directories in the environment."""
    controlled_path = "/usr/local/bin:/usr/bin"
    monkeypatch.setenv("PATH", controlled_path)
    recorded: dict[str, object] = {}

    def fake_run(
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Record the command, environment, and working directory."""
        recorded["cmd"] = cmd
        recorded["env"] = env
        recorded["cwd"] = cwd
        return 0, "installed", ""

    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: None)
    monkeypatch.setattr(bun_common, "run", fake_run)

    global_dir = str(tmp_path / "global")
    global_bin_dir = str(tmp_path / "bin")
    result = run_module(
        bun_global,
        {
            "name": "tool",
            "version": "1.2.3",
            "global_dir": global_dir,
            "global_bin_dir": global_bin_dir,
        },
    )

    assert_equal(
        result["target"], "tool@1.2.3", "bun_global should build versioned target"
    )
    assert_equal(
        recorded["cmd"],
        ["/usr/bin/bun", "install", "-g", "tool@1.2.3"],
        "bun_global should execute install command",
    )
    assert_equal(
        recorded["env"],
        {
            "BUN_INSTALL_GLOBAL_DIR": global_dir,
            "BUN_INSTALL_BIN": global_bin_dir,
            "PATH": f"{global_bin_dir}:{controlled_path}",
        },
        "bun_global should pass resolved Bun paths to subprocess environment",
    )
    assert_is(recorded["cwd"], None, "bun_global install should not override cwd")


def test_bun_global_trusts_installed_package_without_reinstalling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify an installed package is trusted without being reinstalled."""
    controlled_path = "/usr/local/bin:/usr/bin"
    monkeypatch.setenv("PATH", controlled_path)
    recorded: dict[str, object] = {}

    def fake_run(
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Record the trust command, environment, and working directory."""
        recorded["cmd"] = cmd
        recorded["env"] = env
        recorded["cwd"] = cwd
        return 0, "trusted", ""

    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: "1.2.3")
    monkeypatch.setattr(bun_common, "run", fake_run)

    global_dir = tmp_path / "global"
    global_dir.mkdir()
    (global_dir / "package.json").write_text(
        json.dumps({"dependencies": {"tool": "1.2.3"}})
    )
    global_bin_dir = str(tmp_path / "bin")
    result = run_module(
        bun_global,
        {
            "name": "tool",
            "version": "1.2.3",
            "global_dir": str(global_dir),
            "global_bin_dir": global_bin_dir,
            "trust_postinstall": True,
        },
    )

    assert_equal(
        recorded["cmd"],
        ["/usr/bin/bun", "pm", "trust", "tool"],
        "bun_global should trust installed package without reinstalling",
    )
    assert_equal(
        recorded["env"],
        {
            "BUN_INSTALL_GLOBAL_DIR": str(global_dir),
            "BUN_INSTALL_BIN": global_bin_dir,
            "PATH": f"{global_bin_dir}:{controlled_path}",
        },
        "bun_global should pass resolved Bun paths to trust command",
    )
    assert_equal(
        recorded["cwd"],
        str(global_dir),
        "bun_global should run trust in global install dir",
    )
    assert_equal(
        result["trust_cmd"],
        ["/usr/bin/bun", "pm", "trust", "tool"],
        "bun_global should report trust command",
    )


def test_bun_global_treats_zero_script_trust_result_as_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Bun's zero-script trust error is treated as already trusted."""

    def fake_run(
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Return Bun's zero-script trust failure."""
        return (
            1,
            "",
            (
                "error: 0 scripts ran. The following packages are already trusted, "
                "don't have scripts to run, or don't exist:\n - @scope/tool"
            ),
        )

    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: "1.2.3")
    monkeypatch.setattr(bun_common, "run", fake_run)

    global_dir = tmp_path / "global"
    global_dir.mkdir()
    (global_dir / "package.json").write_text(json.dumps({"dependencies": {}}))
    result = run_module(
        bun_global,
        {
            "name": "@scope/tool",
            "version": "1.2.3",
            "global_dir": str(global_dir),
            "global_bin_dir": str(tmp_path / "bin"),
            "trust_postinstall": True,
        },
    )

    assert_equal(
        result["trust_cmd"],
        ["/usr/bin/bun", "pm", "trust", "@scope/tool"],
        "bun_global should report idempotent trust attempts",
    )
    assert_equal(
        result["trust_stderr"],
        "error: 0 scripts ran. The following packages are already trusted, "
        "don't have scripts to run, or don't exist:\n - @scope/tool",
        "bun_global should preserve idempotent trust stderr for diagnostics",
    )
