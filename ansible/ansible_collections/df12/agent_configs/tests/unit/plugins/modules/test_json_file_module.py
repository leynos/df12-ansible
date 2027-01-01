"""Test the JSON structured-file module."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_mode,
    structured_transaction,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    json_file,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_idempotent_then_absent,
    assert_module_fails,
    run_module,
)


def test_json_file_updates_nested_value_idempotently_and_removes(
    tmp_path: Path,
) -> None:
    """Verify json_file writes a nested value, reruns idempotently, and removes it."""
    path = tmp_path / "settings.json"
    path.write_text('{"hooks": {"Stop": []}}\n')
    args = {
        "path": str(path),
        "key": "env.RUSTC_WRAPPER",
        "value": "/home/alice/.local/bin/notdeadyet",
    }

    result = run_module(json_file, args)

    assert result["changed"] is True, (
        f"expected result['changed'] to be True, got {result['changed']!r}"
    )
    rendered = json.loads(path.read_text())
    assert rendered["env"]["RUSTC_WRAPPER"] == "/home/alice/.local/bin/notdeadyet", (
        f"expected JSON env value to be written, got {rendered!r}"
    )
    assert rendered["hooks"] == {"Stop": []}, (
        f"expected existing settings to be preserved, got {rendered!r}"
    )

    assert_idempotent_then_absent(
        json_file,
        args,
        {"path": str(path), "key": "env.RUSTC_WRAPPER", "state": "absent"},
    )
    rendered_after_absent = json.loads(path.read_text())
    assert "RUSTC_WRAPPER" not in rendered_after_absent["env"], (
        f"expected JSON env value to be removed, got {rendered_after_absent!r}"
    )


def test_json_file_absent_missing_file_does_not_create_parent_or_lock(
    tmp_path: Path,
) -> None:
    """An absent-state no-op for a missing file leaves its parent untouched."""
    path = tmp_path / "missing" / "settings.json"

    result = run_module(
        json_file,
        {"path": str(path), "key": "env.RUSTC_WRAPPER", "state": "absent"},
    )

    assert result["changed"] is False, "a missing absent-state file is unchanged"
    assert not path.parent.exists(), "an absent-state no-op must not create parents"
    assert not path.with_name("settings.json.lock").exists(), (
        "an absent-state no-op must not create a sibling lock without its parent"
    )


def test_json_file_absent_missing_parent_returns_before_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent-state no-op must not read a file it cannot have written."""
    path = tmp_path / "missing" / "settings.json"

    def fail_read(*_args: object, **_kwargs: object) -> None:
        """Fail if the transaction reads a file under a missing parent."""
        pytest.fail("an absent-state no-op must not read the configuration")

    monkeypatch.setattr(json_file, "_load_config", fail_read)

    result = run_module(
        json_file,
        {"path": str(path), "key": "env.RUSTC_WRAPPER", "state": "absent"},
    )

    assert result["changed"] is False, "a missing absent-state file is unchanged"


def test_json_file_absent_symlink_loop_parent_fails_instead_of_skipping(
    tmp_path: Path,
) -> None:
    """A parent stat cannot resolve fails the module rather than reporting no change."""
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    path = loop / "settings.json"

    assert_module_fails(
        json_file,
        {"path": str(path), "key": "env.RUSTC_WRAPPER", "state": "absent"},
        f"absent_state failed for {path}",
    )


def test_json_file_absent_does_not_overwrite_a_file_created_after_the_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A peer that creates the file after the parent check keeps its write."""
    path = tmp_path / "settings.json"
    peer_document = {"env": {"RUSTC_WRAPPER": "peer"}}
    path.write_text(json.dumps(peer_document))
    monkeypatch.setattr(
        structured_transaction,
        "absent_state_skips_transaction",
        lambda *_args, **_kwargs: True,
    )

    result = run_module(
        json_file,
        {"path": str(path), "key": "env.RUSTC_WRAPPER", "state": "absent"},
    )

    assert result["changed"] is False, "the skipped transaction reports no change"
    assert json.loads(path.read_text()) == peer_document, (
        "the skipped transaction must not overwrite the peer's write"
    )


def test_json_file_mode_idempotency(tmp_path: Path) -> None:
    """Applying the same mode twice must report changed=False on the second run."""
    for mode_str in ("0644", "1777", "4755"):
        target = str(tmp_path / f"cfg_{mode_str}.json")
        args = {
            "path": target,
            "key": "x",
            "value": 1,
            "state": "present",
            "mode": mode_str,
        }

        first = run_module(json_file, args)
        assert first["changed"] is True, (
            f"mode {mode_str}: expected changed=True on first run"
        )
        second = run_module(json_file, args)
        assert second["changed"] is False, (
            f"mode {mode_str}: expected idempotent mode rerun to report "
            f"changed=False, got {second['changed']!r}"
        )


def test_json_file_reports_write_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify json_file surfaces an atomic-write failure through fail_json."""

    def fail_write(path: str, content: str) -> None:
        """Raise a write failure for JSON write error coverage."""
        message = "disk denied"
        raise OSError(message)

    monkeypatch.setattr(file_mode, "atomic_write_text", fail_write)
    assert_module_fails(
        json_file,
        {
            "path": str(tmp_path / "settings.json"),
            "key": "env.RUSTC_WRAPPER",
            "value": "/home/alice/.local/bin/notdeadyet",
        },
        "Failed to write JSON file",
    )


@pytest.mark.parametrize("key", ["a.b", "outer.a.b"], ids=("first", "deeper"))
def test_an_explicit_null_is_not_replaced_by_an_object(
    tmp_path: Path, key: str
) -> None:
    """A key below ``null`` fails the module and leaves the file untouched."""
    path = tmp_path / "settings.json"
    seed = '{"a": null, "outer": {"a": null}}'
    path.write_text(seed)

    assert_module_fails(
        json_file,
        {"path": str(path), "key": key, "value": "1"},
        "Expected 'a' to be a JSON object",
    )

    assert path.read_text() == seed, "the file must not change"


def test_removing_below_an_explicit_null_changes_nothing(tmp_path: Path) -> None:
    """There is nothing under ``null`` to remove, and ``null`` stays."""
    path = tmp_path / "settings.json"
    seed = '{"a": null}'
    path.write_text(seed)

    result = run_module(json_file, {"path": str(path), "key": "a.b", "state": "absent"})

    assert result["changed"] is False, result
    assert path.read_text() == seed, "the file must not change"
