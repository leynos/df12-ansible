"""Exercise Bun install decisions and no-op requests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import bun_global
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    run_module,
)
from ansible_collections.df12.packaging.plugins.module_utils import bun_common


def test_bun_global_reports_present_package_without_running_install(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify an installed package at the requested version is left alone."""
    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: "1.2.3")
    monkeypatch.setattr(
        bun_common,
        "run",
        lambda module, cmd, env=None: pytest.fail(
            "installed package must be idempotent"
        ),
    )

    result = run_module(
        bun_global,
        {
            "name": "tool",
            "version": "1.2.3",
            "global_dir": str(tmp_path / "global"),
            "global_bin_dir": str(tmp_path / "bin"),
        },
    )

    assert_equal(
        result,
        {
            "changed": False,
            "name": "tool",
            "state": "present",
            "installed_version": "1.2.3",
            "global_dir": str(tmp_path / "global"),
            "global_bin_dir": str(tmp_path / "bin"),
        },
        "bun_global should be idempotent for installed package",
    )


def test_bun_global_reports_the_version_installed_by_this_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Read installed metadata after the installer updates it."""
    global_dir = tmp_path / "global"
    package_json = bun_common.package_json_path(global_dir, "tool")
    package_json.parent.mkdir(parents=True)
    package_json.write_text(json.dumps({"version": "1.0.0"}))

    def fake_run(
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Replace the installed metadata as the Bun installer would."""
        package_json.write_text(json.dumps({"version": "2.0.0"}))
        return 0, "", ""

    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
    monkeypatch.setattr(bun_common, "run", fake_run)
    result = run_module(
        bun_global,
        {
            "name": "tool",
            "version": "2.0.0",
            "global_dir": str(global_dir),
            "global_bin_dir": str(tmp_path / "bin"),
        },
    )
    assert result["previous_version"] == "1.0.0", (
        "the result must retain the old version"
    )
    assert result["installed_version"] == "2.0.0", (
        "the result must report the installed version"
    )


def test_bun_global_reapplies_explicit_spec_to_installed_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reapply specs that cannot be compared to installed versions."""
    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: "1.2.3")
    spec = "git+https://example.com/tool"
    result = run_module(
        bun_global,
        {
            "_ansible_check_mode": True,
            "name": "tool",
            "spec": spec,
            "global_dir": str(tmp_path),
        },
    )
    assert result["changed"] is True, "an explicit spec must be reapplied"
    assert result["cmd"] == ["/usr/bin/bun", "install", "-g", spec], (
        "the installation command must use the explicit spec"
    )


@pytest.mark.parametrize(
    "case",
    [("absent", None, None), ("present", "1.2.3", "1.2.3")],
)
def test_bun_global_noop_needs_no_binary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, str | None, str | None],
) -> None:
    """A satisfied package request requires no executable."""
    state, installed, version = case
    monkeypatch.setattr(
        bun_common, "resolve_binary", lambda value: pytest.fail("unexpected lookup")
    )
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: installed)
    result = run_module(
        bun_global,
        {
            "name": "tool",
            "state": state,
            "version": version,
            "global_dir": str(tmp_path),
        },
    )
    assert result["changed"] is False, "a satisfied request must be unchanged"
    if state == "present":
        assert result["installed_version"] == installed, (
            "the unchanged result must report the installed version"
        )
