"""Unit tests for Codex CLI subagent rollback and failure contracts."""

import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    codex_registry,
)
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_subagent
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_module_fails,
    run_module,
    set_module_args,
)


def test_codex_cli_subagent_rolls_back_file_when_registry_update_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the subagent module restores both snapshots when registry write fails."""
    config_path = tmp_path / "config.toml"
    path = tmp_path / "agents/reviewer.toml"

    def fail_registry(*args: object, **kwargs: object) -> typ.Never:
        """Raise the registry failure that should trigger rollback."""
        assert kwargs["path"] == str(config_path), (
            "the registry write must target the transaction's configuration file"
        )
        message = "registry denied"
        raise codex_cli_subagent.RegistryWriteError(message)

    monkeypatch.setattr(codex_registry, "manage_named_toml_entry_locked", fail_registry)
    assert_module_fails(
        codex_cli_subagent,
        {
            "name": "Reviewer",
            "path": str(path),
            "config_path": str(config_path),
            "description": "Review changes.",
            "developer_instructions": "Inspect the diff.",
        },
        "Failed to register Codex subagent reviewer",
    )
    assert not path.exists(), "expected subagent file to be rolled back"
    assert not config_path.exists(), "expected config file to remain absent"


def test_absent_registry_failure_restores_subagent_and_reports_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Restore the removed subagent when its registry entry cannot be removed."""
    path = tmp_path / "agents" / "reviewer.toml"
    path.parent.mkdir(parents=True)
    content = 'name = "Reviewer"\n'
    path.write_text(content)
    config_path = tmp_path / "config.toml"
    config_path.write_text('[agents.reviewer]\nconfig_file = "reviewer.toml"\n')
    original_config = config_path.read_text()

    def fail_registry(*args: object, **kwargs: object) -> None:
        """Simulate a registry write failure after the subagent was removed."""
        message = "registry denied"
        raise codex_cli_subagent.RegistryWriteError(message)

    monkeypatch.setattr(codex_registry, "manage_named_toml_entry_locked", fail_registry)
    set_module_args({
        "name": "Reviewer",
        "state": "absent",
        "path": str(path),
        "config_path": str(config_path),
    })
    with pytest.raises(AnsibleFailJsonError) as exc:
        codex_cli_subagent.main()

    assert exc.value.args[0]["msg"] == (
        "Failed to unregister Codex subagent reviewer: registry denied"
    ), "the absent operation must report its registry failure"
    assert path.read_text() == content, "the removed subagent must be restored"
    assert config_path.read_text() == original_config, "the registry must be restored"


def test_codex_cli_subagent_restore_snapshot_removes_expanded_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rollback removal should expand home-relative paths before deleting."""
    home = tmp_path / "home"
    target = home / ".codex" / "agents" / "reviewer.toml"
    monkeypatch.setenv("HOME", str(home))
    snapshot, error = codex_cli_subagent.snapshot_path("~/.codex/agents/reviewer.toml")
    assert error is None, "expected snapshot_path to report no error"
    assert snapshot is not None, "expected snapshot_path to return a snapshot"
    target.parent.mkdir(parents=True)
    target.write_text('name = "Reviewer"\n')

    restored, restore_error = codex_cli_subagent.restore_snapshot(snapshot)
    assert (restored, restore_error) == (True, None), (
        "expected restore_snapshot to report success"
    )

    assert not target.exists(), "expected rollback to remove the expanded path"


def test_codex_cli_subagent_restore_snapshot_preserves_mode(tmp_path: Path) -> None:
    """Rollback restore should put file content and mode back together."""
    path = tmp_path / "agents/reviewer.toml"
    path.parent.mkdir(parents=True)
    path.write_text('name = "Reviewer"\n')
    path.chmod(0o640)
    snapshot, error = codex_cli_subagent.snapshot_path(str(path))
    assert error is None, "expected snapshot_path to report no error"
    assert snapshot is not None, "expected snapshot_path to return a snapshot"
    path.write_text('name = "Changed"\n')
    path.chmod(0o600)

    restored, restore_error = codex_cli_subagent.restore_snapshot(snapshot)
    assert (restored, restore_error) == (True, None), (
        "expected restore_snapshot to report success"
    )

    assert path.read_text() == 'name = "Reviewer"\n', (
        "expected path.read_text() to equal 'name = \"Reviewer\"\\n'"
    )
    assert path.stat().st_mode & 0o7777 == 0o640, (
        "expected path.stat().st_mode & 4095 to equal 416"
    )


@pytest.mark.parametrize(
    "extra_args",
    [
        {
            "description": "Review changes.",
            "developer_instructions": "Inspect the diff.",
        },
        {"state": "absent"},
    ],
)
def test_codex_cli_subagent_reraises_unexpected_registry_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra_args: dict[str, object],
) -> None:
    """Verify non-RegistryWriteError exceptions propagate for both update and removal paths."""
    config_path = tmp_path / "config.toml"
    path = tmp_path / "agents/reviewer.toml"

    def fail_registry(*args: object, **kwargs: object) -> None:
        """Raise an unexpected registry failure."""
        message = "unexpected registry failure"
        raise RuntimeError(message)

    monkeypatch.setattr(codex_registry, "manage_named_toml_entry_locked", fail_registry)
    set_module_args({
        "name": "Reviewer",
        "path": str(path),
        "config_path": str(config_path),
        **extra_args,
    })

    with pytest.raises(RuntimeError, match="unexpected registry failure"):
        codex_cli_subagent.main()


def test_codex_cli_subagent_reraises_non_ansible_exceptions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Non-Ansible failure exceptions must propagate, not be swallowed."""

    def fail_registry(*args: object, **kwargs: object) -> None:
        """Raise an unexpected registry failure."""
        message = "boom"
        raise RuntimeError(message)

    monkeypatch.setattr(codex_registry, "manage_named_toml_entry_locked", fail_registry)
    with pytest.raises(RuntimeError, match="boom"):
        run_module(
            codex_cli_subagent,
            {
                "name": "test",
                "path": str(tmp_path / "agents/test.toml"),
                "config_path": str(tmp_path / "config.toml"),
                "state": "present",
                "developer_instructions": "x",
                "description": "y",
            },
        )


def test_codex_cli_subagent_requires_present_fields(tmp_path: Path) -> None:
    """Verify the subagent module rejects state=present without required fields."""
    assert_module_fails(
        codex_cli_subagent,
        {
            "name": "Reviewer",
            "path": str(tmp_path / "reviewer.toml"),
            "description": "Review changes.",
        },
        "developer_instructions is required",
    )
