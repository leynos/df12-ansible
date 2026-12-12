"""Exercise Bun manifest access failures at the reader and module boundaries."""

from pathlib import Path
from types import ModuleType

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    bun_global as agent_configs_bun_global,
)
from ansible_collections.df12.packaging.plugins.module_utils import bun_common
from ansible_collections.df12.packaging.plugins.modules import bun_global
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    set_module_args,
)


def _deny_access(*_args: object, **_kwargs: object) -> None:
    """Simulate a filesystem that refuses metadata and read access."""
    msg = "access denied"
    raise PermissionError(msg)


def _read_manifest(tmp_path: Path, reader: str) -> object:
    """Read the requested optional Bun metadata."""
    if reader == "version":
        return bun_common.read_installed_version(tmp_path / "package.json")
    if reader == "target":
        return bun_common.read_installed_target(tmp_path, "tool")
    return bun_common.is_trusted_dependency(tmp_path, "tool")


@pytest.mark.parametrize("reader", ["version", "target", "trusted"])
def test_missing_manifest_is_an_absent_value(tmp_path: Path, reader: str) -> None:
    """A missing optional manifest retains its documented absence result."""
    result = _read_manifest(tmp_path, reader)
    assert result is (False if reader == "trusted" else None), (
        "missing optional metadata must remain an absent value"
    )


@pytest.mark.parametrize("reader", ["version", "target", "trusted"])
def test_manifest_permission_errors_name_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reader: str
) -> None:
    """Convert an inaccessible manifest into a path-bearing domain error."""
    manifest = tmp_path / "package.json"

    monkeypatch.setattr(Path, "exists", _deny_access)
    monkeypatch.setattr(Path, "open", _deny_access)
    with pytest.raises(ValueError, match="could not be read") as exc:
        _read_manifest(tmp_path, reader)
    assert str(manifest) in str(exc.value), "the error must name the manifest"


@pytest.mark.parametrize("module", [agent_configs_bun_global, bun_global])
def test_bun_main_reports_manifest_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, module: ModuleType
) -> None:
    """Translate inaccessible package metadata into an Ansible failure."""
    manifest = tmp_path / "node_modules" / "tool" / "package.json"

    monkeypatch.setattr(Path, "exists", _deny_access)
    monkeypatch.setattr(Path, "open", _deny_access)
    set_module_args({"name": "tool", "global_dir": str(tmp_path)})
    with pytest.raises(AnsibleFailJsonError) as exc:
        module.main()
    assert exc.value.args[0]["msg"] == f"{manifest} could not be read: access denied", (
        "main must report the original path-bearing failure"
    )
