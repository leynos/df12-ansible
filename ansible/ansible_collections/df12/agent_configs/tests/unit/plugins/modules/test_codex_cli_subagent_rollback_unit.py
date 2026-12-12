"""Test Codex subagent rollback and failure-boundary behaviour."""

import collections.abc as cabc
import dataclasses
import threading
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common,
    codex_registry,
    file_backup,
)
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_subagent
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
    set_module_args,
)


@dataclasses.dataclass(frozen=True, slots=True)
class _ExistingRegistryFiles:
    """Paths and original text for a paired subagent and registry update.

    Attributes
    ----------
    subagent_path : pathlib.Path
        Managed subagent file that must be restored after a failed update.
    registry_path : pathlib.Path
        Codex registry file that must be restored after a failed update.
    subagent_content : str
        Original subagent TOML text.
    registry_content : str
        Original registry TOML text.
    """

    subagent_path: Path
    registry_path: Path
    subagent_content: str
    registry_content: str


def _create_existing_registry_files(tmp_path: Path) -> _ExistingRegistryFiles:
    """Create the original paired files used by rollback tests."""
    config_path = tmp_path / "config.toml"
    path = tmp_path / "agents/reviewer.toml"
    path.parent.mkdir(parents=True)
    subagent_content = (
        'name = "Previous reviewer"\n'
        'description = "Previous description."\n'
        'developer_instructions = "Previous instructions."\n'
    )
    registry_content = (
        "[agents.reviewer]\n"
        'description = "Previous description."\n'
        'config_file = "agents/previous.toml"\n'
    )
    path.write_text(subagent_content)
    path.chmod(0o640)
    config_path.write_text(registry_content)
    config_path.chmod(0o600)
    return _ExistingRegistryFiles(path, config_path, subagent_content, registry_content)


def _assert_existing_registry_files_restored(files: _ExistingRegistryFiles) -> None:
    """Assert rollback restores both files and their original modes."""
    assert files.subagent_path.read_text() == files.subagent_content, (
        "expected rollback to restore the existing subagent content"
    )
    assert files.subagent_path.stat().st_mode & 0o7777 == 0o640, (
        "expected rollback to restore the existing subagent mode"
    )
    assert files.registry_path.read_text() == files.registry_content, (
        "expected rollback to restore the existing registry content"
    )
    assert files.registry_path.stat().st_mode & 0o7777 == 0o600, (
        "expected rollback to restore the existing registry mode"
    )


def test_codex_cli_subagent_absent_locks_paired_file_removal(
    tmp_path: Path,
) -> None:
    """A registry lock protects subagent removal even when its parent is missing."""
    config_path = tmp_path / "missing" / "config.toml"
    subagent_path = tmp_path / "agents" / "reviewer.toml"
    subagent_path.parent.mkdir()
    subagent_path.write_text('name = "Reviewer"\n')

    result = run_module(
        codex_cli_subagent,
        {
            "name": "Reviewer",
            "path": str(subagent_path),
            "config_path": str(config_path),
            "state": "absent",
        },
    )

    assert result["changed"] is True, "absent state must remove the subagent file"
    assert not subagent_path.exists(), "the subagent file should be removed"
    assert config_path.parent.exists(), "the paired transaction must establish its lock"
    assert config_path.with_name("config.toml.lock").exists(), (
        "the registry lock must cover the paired file removal"
    )
    assert not config_path.exists(), "a missing registry must remain absent"


def _registry_failure_after_partial_write(
    files: _ExistingRegistryFiles,
    failure: Exception,
) -> cabc.Callable[..., typ.Never]:
    """Return a registry writer that mutates both files before failing."""

    def fail_after_registry_write(*_args: object, **_kwargs: object) -> typ.Never:
        """Simulate partial writes after the module has published the new file."""
        current_subagent = (
            files.subagent_path.read_text() if files.subagent_path.exists() else None
        )
        assert current_subagent != files.subagent_content, (
            "expected the subagent file to change before registry registration"
        )
        if files.subagent_path.exists():
            files.subagent_path.chmod(0o600)
        files.registry_path.write_text(
            "[agents.reviewer]\n"
            'description = "Partial update."\n'
            'config_file = "agents/reviewer.toml"\n'
        )
        files.registry_path.chmod(0o644)
        if files.subagent_path.exists():
            assert files.subagent_path.stat().st_mode & 0o7777 == 0o600, (
                "expected the subagent file mode to change before registry failure"
            )
        else:
            assert current_subagent is None, (
                "the absent-state operation removed the file"
            )
        assert files.registry_path.read_text() != files.registry_content, (
            "expected the registry file to change before registry failure"
        )
        assert files.registry_path.stat().st_mode & 0o7777 == 0o644, (
            "expected the registry file mode to change before registry failure"
        )
        raise failure

    return fail_after_registry_write


def test_codex_cli_subagent_rolls_back_file_when_registry_update_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the subagent module restores both snapshots when registry write fails."""
    config_path = tmp_path / "config.toml"
    path = tmp_path / "agents/reviewer.toml"
    failure_message = "registry denied"

    def fail_registry(*_args: object, **_kwargs: object) -> typ.Never:
        """Raise the registry failure that should trigger rollback."""
        raise codex_cli_subagent.RegistryWriteError(failure_message)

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


@pytest.mark.parametrize("state", ["present", "absent"])
def test_codex_subagent_rollback_preserves_concurrent_registry_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    """A failed update must not roll back a cooperating writer's registry change."""
    config_path = tmp_path / "config.toml"
    original_content = '[agents.original]\nmodel = "old"\n'
    config_path.write_text(original_content)
    subagent_path = tmp_path / "agents/reviewer.toml"
    if state == "absent":
        subagent_path.parent.mkdir(parents=True)
        subagent_path.write_text('name = "Reviewer"\n')
    concurrent_content = '[agents.original]\nmodel = "new"\n'
    blocked = threading.Event()
    real_restore_snapshot = file_backup.restore_snapshot

    def assert_peer_blocked(snapshot: file_backup.FileSnapshot) -> tuple[bool, str]:
        """Prove the peer cannot publish while rollback restores snapshots."""
        assert config_path.read_text() == original_content, "the peer published early"
        return real_restore_snapshot(snapshot)

    monkeypatch.setattr(file_backup, "restore_snapshot", assert_peer_blocked)

    def write_concurrently() -> None:
        """Update the registry under its cooperative sibling lock."""
        with agent_config_common.file_lock(str(config_path), on_wait=blocked.set):
            config_path.write_text(concurrent_content)

    worker = threading.Thread(target=write_concurrently, daemon=True)

    def fail_registry(*_args: object, **_kwargs: object) -> typ.Never:
        """Start a peer writer, prove it blocks, then fail the registry."""
        worker.start()
        assert blocked.wait(timeout=5), "concurrent writer did not block on the lock"
        message = "registry denied"
        raise codex_cli_subagent.RegistryWriteError(message)

    monkeypatch.setattr(codex_registry, "manage_named_toml_entry_locked", fail_registry)
    assert_module_fails(
        codex_cli_subagent,
        {
            "name": "Reviewer",
            "state": state,
            "path": str(subagent_path),
            "config_path": str(config_path),
            "description": "Review changes.",
            "developer_instructions": "Inspect the diff.",
        },
        f"Failed to {'register' if state == 'present' else 'unregister'} Codex subagent reviewer",
    )
    worker.join(timeout=5)
    assert not worker.is_alive(), "concurrent writer did not finish after rollback"
    assert config_path.read_text() == concurrent_content, (
        "rollback must not overwrite a cooperating writer's registry update"
    )


def test_codex_cli_subagent_restores_existing_files_when_registry_write_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Restore both existing files after a partial registry write."""
    files = _create_existing_registry_files(tmp_path)
    failure_message = "registry denied"

    fail_after_registry_write = _registry_failure_after_partial_write(
        files,
        codex_cli_subagent.RegistryWriteError(failure_message),
    )
    monkeypatch.setattr(
        codex_registry,
        "manage_named_toml_entry_locked",
        fail_after_registry_write,
    )
    assert_module_fails(
        codex_cli_subagent,
        {
            "name": "Reviewer",
            "path": str(files.subagent_path),
            "config_path": str(files.registry_path),
            "description": "Review changes.",
            "developer_instructions": "Inspect the diff.",
        },
        "Failed to register Codex subagent reviewer",
    )

    _assert_existing_registry_files_restored(files)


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
        "snapshot restore should reinstate the original file content"
    )
    assert path.stat().st_mode & 0o7777 == 0o640, (
        "snapshot restore should reinstate the original file mode"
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
    extra_args: dict[str, str],
) -> None:
    """Restore both files before propagating unexpected registry errors."""
    files = _create_existing_registry_files(tmp_path)
    failure_message = "unexpected registry failure"

    fail_after_registry_write = _registry_failure_after_partial_write(
        files,
        RuntimeError(failure_message),
    )
    monkeypatch.setattr(
        codex_registry,
        "manage_named_toml_entry_locked",
        fail_after_registry_write,
    )
    set_module_args({
        "name": "Reviewer",
        "path": str(files.subagent_path),
        "config_path": str(files.registry_path),
        **extra_args,
    })

    with pytest.raises(RuntimeError, match=failure_message):
        codex_cli_subagent.main()
    _assert_existing_registry_files_restored(files)


def test_codex_cli_subagent_reraises_non_ansible_exceptions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Non-Ansible failure exceptions must propagate, not be swallowed."""
    failure_message = "boom"

    def fail_registry(*_args: object, **_kwargs: object) -> typ.Never:
        """Raise an unexpected registry failure."""
        raise RuntimeError(failure_message)

    monkeypatch.setattr(codex_registry, "manage_named_toml_entry_locked", fail_registry)
    with pytest.raises(RuntimeError, match=failure_message):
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
