"""Unit tests for the shared file_rollback helpers.

These tests exercise ``snapshot_path`` and ``restore_snapshot`` directly
against a temporary directory so the round-trip contract (capture
content + permissions, restore them, handle absence) can be verified
without a full ``AnsibleModule`` instance.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses as dc
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common,
    file_rollback,
)


def _snapshot(target: str | Path) -> file_rollback.FileSnapshot:
    """Capture *target* and assert the helper reported success."""
    snapshot, error = file_rollback.snapshot_path(str(target))
    assert error is None, "expected snapshot_path to report no error"
    assert snapshot is not None, "expected snapshot_path to return a snapshot"
    return snapshot


def test_snapshot_path_records_absent_file_as_none_content(tmp_path: Path) -> None:
    """A missing file is captured with ``content=None`` and ``mode=None``."""
    target = tmp_path / "missing.toml"
    snapshot = _snapshot(target)
    assert snapshot.content is None, "expected snapshot.content to be None"
    assert snapshot.mode is None, "expected snapshot.mode to be None"
    assert snapshot.path == target.resolve(), (
        "expected snapshot.path to equal target.resolve()"
    )


def test_snapshot_path_records_present_file_content_and_mode(
    tmp_path: Path,
) -> None:
    """A present file is captured with its text content and permission bits."""
    target = tmp_path / "config.toml"
    target.write_text('key = "value"\n', encoding="utf-8")
    target.chmod(0o640)
    snapshot = _snapshot(target)
    assert snapshot.content == 'key = "value"\n', (
        "expected snapshot.content to equal 'key = \"value\"\\n'"
    )
    assert snapshot.mode == 0o640, "expected snapshot.mode to equal 416"


def test_snapshot_path_returns_error_for_invalid_utf8(tmp_path: Path) -> None:
    """A file that is not valid UTF-8 is reported, not raised."""
    target = tmp_path / "config.toml"
    target.write_bytes(b"\xff\xfe\x00\x00")

    snapshot, error = file_rollback.snapshot_path(str(target))

    assert snapshot is None, "expected snapshot_path to return no snapshot"
    assert error is not None, "expected snapshot_path to return an error"
    assert "Failed to snapshot" in error, "expected the error to name the operation"
    assert "utf-8" in error.lower(), "expected the error to name the encoding"


_SNAPSHOT_FAILURE_CAUSE = "path operation failed"


def _fail_path_operation(self: Path) -> Path:
    """Raise the path-operation failure that snapshot_path must report."""
    raise RuntimeError(_SNAPSHOT_FAILURE_CAUSE)


@dc.dataclass(frozen=True, slots=True)
class _SnapshotFailCase:
    """One path operation that fails and the input it is applied to."""

    patch_attr: str
    input_path: str


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _SnapshotFailCase("resolve", "loop.toml"),
            id="resolve_fails",
        ),
        pytest.param(
            _SnapshotFailCase("expanduser", "~missing/config.toml"),
            id="expanduser_fails",
        ),
    ],
)
def test_snapshot_path_returns_error_when_path_operation_fails(
    monkeypatch: pytest.MonkeyPatch,
    case: _SnapshotFailCase,
) -> None:
    """A path-operation failure is returned against the original input path."""
    monkeypatch.setattr(Path, case.patch_attr, _fail_path_operation)

    snapshot, error = file_rollback.snapshot_path(case.input_path)

    assert snapshot is None, "expected snapshot_path to return no snapshot"
    assert error is not None, "expected snapshot_path to return an error"
    assert f"Failed to snapshot {case.input_path}" in error, (
        "expected the error to name the operation and the original input path"
    )
    assert _SNAPSHOT_FAILURE_CAUSE in error, "expected the error to include the cause"


def test_restore_snapshot_removes_file_when_originally_absent(
    tmp_path: Path,
) -> None:
    """An "absent" snapshot removes a file written between capture and restore."""
    target = tmp_path / "config.toml"
    snapshot = _snapshot(target)
    target.write_text("partial change", encoding="utf-8")
    restored, restore_error = file_rollback.restore_snapshot(snapshot)
    assert (restored, restore_error) == (True, None), (
        "expected restore_snapshot to report success"
    )
    assert not target.exists(), "absent-state restore must remove the partial write"


def test_restore_snapshot_uses_missing_ok_for_absent_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Absent-file restore should tolerate a concurrent delete."""
    target = tmp_path / "config.toml"
    target.write_text("partial change", encoding="utf-8")
    snapshot = file_rollback.FileSnapshot(target, None, None)
    missing_ok_values: list[bool] = []

    def record_unlink(self: Path, *, missing_ok: bool = False) -> None:
        """Record the ``missing_ok`` flag restore_snapshot passes to unlink."""
        missing_ok_values.append(missing_ok)

    monkeypatch.setattr(Path, "unlink", record_unlink)

    restored, restore_error = file_rollback.restore_snapshot(snapshot)

    assert (restored, restore_error) == (True, None), (
        "expected restore_snapshot to report success"
    )
    assert missing_ok_values == [True], (
        "expected restore_snapshot to tolerate an already-deleted target"
    )


@dc.dataclass(frozen=True, slots=True)
class _RestoreFailCase:
    """One restore operation that should fail and its monkeypatch target."""

    content: str | None
    mode: int | None
    patch_target: object
    patch_attr: str
    patch_fn: cabc.Callable[..., None]


def _fail_unlink(self: Path, *, missing_ok: bool = False) -> None:
    """Raise the unlink failure that restore_snapshot must report."""
    message = "permission denied"
    raise OSError(message)


def _fail_write(path: str, content: str) -> None:
    """Raise the write failure that restore_snapshot must report."""
    message = "permission denied"
    raise OSError(message)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _RestoreFailCase(None, None, Path, "unlink", _fail_unlink),
            id="unlink_fails",
        ),
        pytest.param(
            _RestoreFailCase(
                'name = "Reviewer"\n',
                0o640,
                agent_config_common,
                "atomic_write_text",
                _fail_write,
            ),
            id="write_fails",
        ),
    ],
)
def test_restore_snapshot_returns_error_when_operation_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: _RestoreFailCase,
) -> None:
    """A failed restore returns a diagnostic instead of failing the module."""
    target = tmp_path / "config.toml"
    snapshot = file_rollback.FileSnapshot(target, case.content, case.mode)

    monkeypatch.setattr(case.patch_target, case.patch_attr, case.patch_fn)

    restored, error = file_rollback.restore_snapshot(snapshot)

    assert restored is False, "expected restore_snapshot to report failure"
    assert error is not None, "expected restore_snapshot to return an error"
    assert "Failed to roll back" in error, "expected the error to name the operation"
    assert str(target) in error, "expected the error to name the target path"


def test_restore_snapshot_round_trips_content_and_mode(tmp_path: Path) -> None:
    """The capture/restore round trip puts content and mode back exactly."""
    target = tmp_path / "config.toml"
    target.write_text('key = "original"\n', encoding="utf-8")
    target.chmod(0o600)
    snapshot = _snapshot(target)
    target.write_text('key = "changed"\n', encoding="utf-8")
    target.chmod(0o644)
    restored, restore_error = file_rollback.restore_snapshot(snapshot)
    assert (restored, restore_error) == (True, None), (
        "expected restore_snapshot to report success"
    )
    assert target.read_text(encoding="utf-8") == 'key = "original"\n', (
        "expected target.read_text(encoding='utf-8') to equal 'key = \"original\"\\n'"
    )
    assert target.stat().st_mode & 0o7777 == 0o600, (
        "expected target.stat().st_mode & 4095 to equal 384"
    )


def test_snapshot_path_expands_home_relative_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ``~/...`` path is expanded so the snapshot points at the resolved file."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    snapshot = _snapshot("~/.codex/agents/reviewer.toml")
    assert str(snapshot.path).startswith(str(home.resolve())), (
        "snapshot path must be expanded relative to $HOME, not left as ~"
    )
