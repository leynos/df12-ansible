"""Test shared Bun metadata and environment helpers."""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

from ansible_collections.df12.packaging.plugins.module_utils import bun_common
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    assert_is,
)

if typ.TYPE_CHECKING:
    import pytest


def test_bun_package_json_path_handles_scoped_packages() -> None:
    """Verify scoped package names resolve beneath ``node_modules``."""
    assert_equal(
        bun_common.package_json_path(Path("/global"), "@scope/tool"),
        Path("/global/node_modules/@scope/tool/package.json"),
        "bun_common.package_json_path should handle scoped package paths",
    )


def test_bun_read_installed_version(tmp_path: Path) -> None:
    """Verify the installed version is read from package metadata when present."""
    package_json = tmp_path / "package.json"
    assert_is(
        bun_common.read_installed_version(package_json),
        None,
        "bun_common.read_installed_version should return None for missing metadata",
    )
    package_json.write_text(json.dumps({"version": "1.2.3"}))
    assert_equal(
        bun_common.read_installed_version(package_json),
        "1.2.3",
        "bun_common.read_installed_version should read package version",
    )


def test_bun_is_trusted_dependency(tmp_path: Path) -> None:
    """Verify trust detection reads ``trustedDependencies`` from the global manifest."""
    global_dir = tmp_path / "global"
    global_dir.mkdir()
    package_json = global_dir / "package.json"
    assert_is(
        bun_common.is_trusted_dependency(global_dir, "@scope/tool"),
        False,
        "bun_common.is_trusted_dependency should return False without package metadata",
    )
    package_json.write_text(json.dumps({"trustedDependencies": ["@scope/tool"]}))
    assert_is(
        bun_common.is_trusted_dependency(global_dir, "@scope/tool"),
        True,
        "bun_common.is_trusted_dependency should detect trusted package",
    )


def test_bun_build_env_adds_global_bin_dir_to_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the Bun environment prepends the global bin directory to ``PATH``."""
    controlled_path = "/usr/local/bin:/usr/bin"
    monkeypatch.setenv("PATH", controlled_path)
    global_bin_dir = tmp_path / "bin"
    env = bun_common.build_bun_env(tmp_path / "global", global_bin_dir)
    assert_equal(
        env["PATH"],
        f"{global_bin_dir!s}:{controlled_path}",
        "bun_global should expose Bun shims to package lifecycle scripts",
    )
