"""Exercise Bun package decisions and manifest boundaries."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import bun_common
from ansible_collections.df12.packaging.plugins.modules import bun_global
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    run_module,
    set_module_args,
)


@pytest.mark.parametrize("state", ["present", "absent"])
def test_bun_noop_does_not_resolve_binary(
    state: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An already satisfied package does not require an executable."""
    monkeypatch.setattr(
        bun_common,
        "read_installed_version",
        lambda path: "1.2.3" if state == "present" else None,
    )
    monkeypatch.setattr(
        bun_common, "resolve_binary", lambda value: pytest.fail("unexpected lookup")
    )
    result = run_module(bun_global, {"name": "tool", "state": state})
    assert result["changed"] is False, "satisfied requests should report no change"


def test_bun_global_reapplies_spec_for_installed_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plan a repeated install when the supplied spec cannot be compared."""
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
    assert result["changed"] is True, "a changed target should require installation"
    assert result["cmd"] == ["/usr/bin/bun", "install", "-g", spec], (
        "the install command should preserve the requested target"
    )


def test_bun_spec_matching_recorded_target_is_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A recorded matching spec is satisfied without resolving Bun."""
    spec = "git+https://example.com/tool#revision"
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: "1.0.0")
    monkeypatch.setattr(bun_common, "read_installed_target", lambda path, name: spec)
    monkeypatch.setattr(
        bun_common, "resolve_binary", lambda value: pytest.fail("unexpected lookup")
    )
    result = run_module(
        bun_global, {"name": "tool", "spec": spec, "global_dir": str(tmp_path)}
    )
    assert result["changed"] is False, "satisfied requests should report no change"


def test_read_installed_target_uses_dependency_entry(tmp_path: Path) -> None:
    """Read recorded string targets and ignore missing or malformed entries."""
    manifest = tmp_path / "package.json"
    assert bun_common.read_installed_target(tmp_path, "tool") is None, (
        "missing or malformed dependency entries should have no target"
    )
    manifest.write_text(
        json.dumps({"dependencies": {"tool": "git+https://example.com/tool"}})
    )
    assert (
        bun_common.read_installed_target(tmp_path, "tool")
        == "git+https://example.com/tool"
    ), "the recorded dependency target should be returned"
    manifest.write_text(json.dumps({"dependencies": {"tool": 1}}))
    assert bun_common.read_installed_target(tmp_path, "tool") is None, (
        "missing or malformed dependency entries should have no target"
    )


def test_bun_spec_changed_from_recorded_target_is_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A moved spec is installed even when the package is present."""
    monkeypatch.setattr(bun_common, "read_installed_version", lambda path: "1.0.0")
    monkeypatch.setattr(
        bun_common,
        "read_installed_target",
        lambda path, name: "git+https://example.com/tool#old",
    )
    monkeypatch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
    spec = "git+https://example.com/tool#new"
    result = run_module(
        bun_global,
        {
            "_ansible_check_mode": True,
            "name": "tool",
            "spec": spec,
            "global_dir": str(tmp_path),
        },
    )
    assert result["changed"] is True, "a changed target should require installation"
    assert result["cmd"] == ["/usr/bin/bun", "install", "-g", spec], (
        "the install command should preserve the requested target"
    )


@pytest.mark.parametrize("field", ["name", "spec", "version"])
@pytest.mark.parametrize("value", ["", " ", "\t\n"])
def test_bun_rejects_blank_requests(field: str, value: str) -> None:
    """Report the supplied blank request field without attempting an install."""
    args = {"name": "tool", field: value}
    set_module_args(args)
    with pytest.raises(AnsibleFailJsonError) as exc:
        bun_global.main()
    assert (
        exc.value.args[0]["msg"] == f"bun_global {field} must not be empty: {value!r}"
    ), "the failure should identify the blank field and value"


def test_bun_unreadable_manifest_names_path(tmp_path: Path) -> None:
    """Report a directory occupying the manifest path as a domain error."""
    manifest = tmp_path / "package.json"
    manifest.mkdir()
    with pytest.raises(ValueError, match="could not be read") as exc:
        bun_common.read_json_document(manifest)
    assert str(manifest) in str(exc.value), "the failure should name the manifest"


@pytest.mark.parametrize("document", [[], 1, None, "text"])
def test_bun_manifest_root_shapes_are_safe(tmp_path: Path, document: object) -> None:
    """Treat non-object manifests as lacking version, target and trust data."""
    manifest = tmp_path / "package.json"
    manifest.write_text(json.dumps(document))
    assert bun_common.read_installed_version(manifest) is None, (
        "non-object roots have no version"
    )
    assert bun_common.read_installed_target(tmp_path, "tool") is None, (
        "missing or malformed dependency entries should have no target"
    )
    assert not bun_common.is_trusted_dependency(tmp_path, "tool"), (
        "non-object roots contain no trust list"
    )
