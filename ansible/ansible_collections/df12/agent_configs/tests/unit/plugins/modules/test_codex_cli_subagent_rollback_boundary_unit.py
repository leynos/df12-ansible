"""Test the Ansible boundary around Codex subagent rollback failures."""

import collections.abc as cabc
import dataclasses
import json
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    codex_registry,
    config_lock,
    file_backup,
)
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_subagent
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    FakeModule,
    set_module_args,
)


@dataclasses.dataclass
class _LoggingFakeModule(FakeModule):
    """Fake module that captures structured log messages."""

    logs: list[str] = dataclasses.field(default_factory=list)
    log: cabc.Callable[[str], None] = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        """Bind the module log sink to the captured message list."""
        self.log = self.logs.append


def test_codex_cli_subagent_reports_restore_failure_at_module_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rollback should try both restores before failing at the module boundary."""
    config_path = tmp_path / "config.toml"
    path = tmp_path / "agents/reviewer.toml"
    restored_paths: list[Path] = []

    def fail_registry(*_args: object, **_kwargs: object) -> typ.Never:
        """Raise the registry failure that should trigger rollback."""
        message = "registry denied"
        raise codex_cli_subagent.RegistryWriteError(message)

    def fail_restore(snapshot: file_backup.FileSnapshot) -> tuple[bool, str]:
        """Return the decoupled restore failure tuple."""
        restored_paths.append(snapshot.path)
        return False, f"Failed to roll back {snapshot.path}: permission denied"

    monkeypatch.setattr(codex_registry, "manage_named_toml_entry_locked", fail_registry)
    monkeypatch.setattr(file_backup, "restore_snapshot", fail_restore)

    set_module_args({
        "name": "Reviewer",
        "path": str(path),
        "config_path": str(config_path),
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
    })
    with pytest.raises(AnsibleFailJsonError) as exc:
        codex_cli_subagent.main()

    message = str(exc.value.args[0]["msg"])
    assert path.resolve() in restored_paths, (
        "expected rollback to attempt the subagent file restore"
    )
    assert config_path.resolve() in restored_paths, (
        "expected rollback to attempt the registry file restore"
    )
    assert "Failed to roll back Codex subagent reviewer" in message, (
        "expected the failure to name the rollback context"
    )
    assert "registry denied" in message, (
        "expected the failure to retain the original registry error"
    )
    assert str(path.resolve()) in message, (
        "expected the failure to include the subagent restore diagnostic"
    )
    assert str(config_path.resolve()) in message, (
        "expected the failure to include the registry restore diagnostic"
    )


@pytest.mark.parametrize(
    "extra_args",
    [
        pytest.param(
            {
                "description": "Review changes.",
                "developer_instructions": "Inspect the diff.",
            },
            id="present",
        ),
        pytest.param({"state": "absent"}, id="absent"),
    ],
)
def test_codex_cli_subagent_reports_snapshot_failure_at_module_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra_args: dict[str, str],
) -> None:
    """Snapshot capture failures should fail at the module boundary."""

    def fail_snapshot(path: str) -> tuple[None, str]:
        """Return the decoupled snapshot failure tuple."""
        return None, f"Failed to snapshot {path}: permission denied"

    path = tmp_path / "agents/reviewer.toml"
    monkeypatch.setattr(file_backup, "snapshot_path", fail_snapshot)

    set_module_args({
        "name": "Reviewer",
        "path": str(path),
        "config_path": str(tmp_path / "config.toml"),
        **extra_args,
    })
    with pytest.raises(AnsibleFailJsonError) as exc:
        codex_cli_subagent.main()

    assert str(exc.value.args[0]["msg"]) == (
        f"Failed to snapshot {path}: permission denied"
    ), "expected the snapshot diagnostic to reach the module boundary"


def test_snapshot_path_or_fail_logs_snapshot_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Snapshot failures should emit a structured log before failing."""
    module = _LoggingFakeModule()

    def fail_snapshot(path: str) -> tuple[None, str]:
        """Return the decoupled snapshot failure tuple."""
        return None, f"Failed to snapshot {path}: permission denied"

    monkeypatch.setattr(file_backup, "snapshot_path", fail_snapshot)

    with pytest.raises(AnsibleFailJsonError):
        codex_registry._snapshot_path_or_fail(module, "~missing/config.toml")

    assert module.logs, "expected a structured log line before failing"
    payload = json.loads(module.logs[-1])
    assert payload["operation"] == "codex_cli_subagent", (
        "expected the log to name the module operation"
    )
    assert payload["action"] == "snapshot_failed", (
        "expected the log to record the snapshot failure action"
    )
    assert payload["path"] == "~missing/config.toml", (
        "expected the log to record the original input path"
    )
    assert "Failed to snapshot" in payload["error"], (
        "expected the log to include the snapshot diagnostic"
    )


def test_rollback_after_registry_failure_logs_each_restore_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every failed snapshot restore should emit path-specific diagnostics."""
    module = _LoggingFakeModule()
    ctx = codex_registry.SubagentContext(
        path=str(tmp_path / "agents/reviewer.toml"),
        config_path=str(tmp_path / "config.toml"),
        slug="reviewer",
    )
    path_snapshot = file_backup.FileSnapshot(
        tmp_path / "agents/reviewer.toml", None, None
    )
    config_snapshot = file_backup.FileSnapshot(tmp_path / "config.toml", None, None)
    run = codex_registry._RegistryRun(
        ctx=ctx,
        lock=config_lock.LockReport(outcome="acquired", wait_ms=0),
        rollback_state=codex_registry._RegistryRollbackState(
            changed_file=True,
            path_snapshot=path_snapshot,
            config_snapshot=config_snapshot,
        ),
    )

    def fail_restore(snapshot: file_backup.FileSnapshot) -> tuple[bool, str]:
        """Return the decoupled restore failure tuple."""
        return False, f"Failed to roll back {snapshot.path}: permission denied"

    monkeypatch.setattr(file_backup, "restore_snapshot", fail_restore)

    with pytest.raises(AnsibleFailJsonError):
        codex_registry._rollback_after_registry_failure(
            module,
            run,
            codex_registry.RegistryWriteError("registry denied"),
        )

    restore_logs = [
        json.loads(line)
        for line in module.logs
        if json.loads(line).get("action") == "restore_failed"
    ]
    assert [payload["path"] for payload in restore_logs] == [
        str(path_snapshot.path),
        str(config_snapshot.path),
    ], "expected one restore log per snapshot, in rollback order"
    assert all(payload["slug"] == "reviewer" for payload in restore_logs), (
        "expected every restore log to name the subagent slug"
    )
    assert all(
        payload["registry_error"] == "registry denied" for payload in restore_logs
    ), "expected every restore log to retain the registry error"
    assert all("permission denied" in payload["error"] for payload in restore_logs), (
        "expected every restore log to include the restore diagnostic"
    )
