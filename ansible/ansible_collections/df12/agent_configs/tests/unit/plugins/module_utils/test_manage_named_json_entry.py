"""Tests for the JSON registry and hook helpers.

Run them with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_manage_named_json_entry.py
"""

from __future__ import annotations

import fcntl
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_hook_groups,
    config_lock,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
    ModuleFailureError,
    assert_equal,
    assert_is,
)


def test_manage_named_json_entry_creates_updates_and_removes(
    fake_module: FakeModule,
    settings_path: Path,
) -> None:
    """manage_named_json_entry should create, update, and remove entries."""
    changed, data = common.manage_named_json_entry(
        fake_module,
        str(settings_path),
        root_key="mcpServers",
        name="repo",
        desired={"command": "old"},
        state="present",
    )

    assert_is(changed, True, "manage_named_json_entry should create missing entry")
    assert_equal(
        data,
        {"mcpServers": {"repo": {"command": "old"}}},
        "manage_named_json_entry should return created data",
    )
    assert_equal(
        json.loads(settings_path.read_text()),
        data,
        "manage_named_json_entry should write created data",
    )

    changed, data = common.manage_named_json_entry(
        fake_module,
        str(settings_path),
        root_key="mcpServers",
        name="repo",
        desired={"command": "old"},
        state="present",
    )

    assert_is(changed, False, "manage_named_json_entry should be idempotent")
    assert_equal(
        data,
        {"mcpServers": {"repo": {"command": "old"}}},
        "manage_named_json_entry should keep data unchanged",
    )

    changed, data = common.manage_named_json_entry(
        fake_module,
        str(settings_path),
        root_key="mcpServers",
        name="repo",
        desired=None,
        state="absent",
    )

    assert_is(changed, True, "manage_named_json_entry should remove existing entry")
    assert_equal(
        data, {}, "manage_named_json_entry should return empty data after removal"
    )
    assert_equal(
        json.loads(settings_path.read_text()),
        {},
        "manage_named_json_entry should write removal",
    )


def test_manage_named_json_entry_check_mode_does_not_write(settings_path: Path) -> None:
    """manage_named_json_entry should report check-mode changes without writes."""
    changed, data = common.manage_named_json_entry(
        FakeModule(check_mode=True),
        str(settings_path),
        root_key="mcpServers",
        name="repo",
        desired={"command": "mcp"},
        state="present",
    )

    assert_is(changed, True, "manage_named_json_entry check mode should report change")
    assert_equal(
        data,
        {"mcpServers": {"repo": {"command": "mcp"}}},
        "manage_named_json_entry check mode should return desired data",
    )
    assert not settings_path.exists(), (
        "manage_named_json_entry check mode should not write file"
    )
    lock_path = settings_path.with_name(f"{settings_path.name}.lock")
    assert not lock_path.exists(), (
        "manage_named_json_entry check mode should not create a lock file"
    )


def test_manage_named_json_entry_absent_missing_parent_is_side_effect_free(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """Removing an entry from a missing file must not create its parent."""
    settings_path = tmp_path / "missing" / "settings.json"

    changed, data = common.manage_named_json_entry(
        fake_module,
        str(settings_path),
        root_key="mcpServers",
        name="repo",
        desired=None,
        state="absent",
    )

    assert not changed, "a missing absent-state entry should be unchanged"
    assert data == {}, "a missing file should produce an empty result"
    assert not settings_path.parent.exists(), "absent state must not create parent dirs"
    assert not settings_path.with_name("settings.json.lock").exists(), (
        "absent state must not create a sibling lock without its parent"
    )


def test_manage_named_json_entry_waits_for_shared_file_lock(
    fake_module: FakeModule,
    settings_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Block an update until another cooperative reader releases the lock."""
    settings_path.write_text("{}\n")
    lock_path = settings_path.with_name(f"{settings_path.name}.lock")
    lock_fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
    attempted = threading.Event()

    def write_entry() -> tuple[bool, common.ConfigurationMapping]:
        """Run the JSON update in the worker thread."""
        return common.manage_named_json_entry(
            fake_module,
            str(settings_path),
            root_key="mcpServers",
            name="repo",
            desired={"command": "mcp-context-pack"},
            state="present",
        )

    original_flock = fcntl.flock

    def observe_exclusive_lock(fd: int, operation: int) -> None:
        """Signal immediately before the worker attempts its exclusive lock."""
        if operation == fcntl.LOCK_EX:
            attempted.set()
        original_flock(fd, operation)

    monkeypatch.setattr(config_lock.fcntl, "flock", observe_exclusive_lock)
    with ThreadPoolExecutor(max_workers=1) as executor:
        fcntl.flock(lock_fd, fcntl.LOCK_SH)
        try:
            future = executor.submit(write_entry)
            assert attempted.wait(timeout=5), "JSON update did not attempt its lock"
            assert not wait([future], timeout=0.3).done, (
                "JSON update completed while another process held the shared lock"
            )
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)
        result = future.result(timeout=5)

    assert result == (
        True,
        {"mcpServers": {"repo": {"command": "mcp-context-pack"}}},
    ), "JSON update should report the expected changed configuration"
    assert json.loads(settings_path.read_text()) == result[1], (
        "JSON update should persist the configuration after lock release"
    )


def test_manage_named_json_entry_rejects_bad_roots(settings_path: Path) -> None:
    """manage_named_json_entry should reject non-object root values."""
    settings_path.write_text(json.dumps({"mcpServers": []}))

    with pytest.raises(ModuleFailureError) as exc:
        common.manage_named_json_entry(
            FakeModule(),
            str(settings_path),
            root_key="mcpServers",
            name="repo",
            desired={},
            state="present",
        )

    assert "Expected 'mcpServers' to be a JSON object" in exc.value.args[0]["msg"], (
        "manage_named_json_entry should reject non-object roots"
    )


def test_manage_hook_json_check_mode_does_not_write(
    settings_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check mode should return a hook update without publishing it."""
    original_data = {
        "hooks": {
            "Stop": [
                {
                    "matcher": "Bash",
                    "hooks": [{"type": "command", "command": "lint", "timeout": 30}],
                }
            ]
        }
    }
    settings_path.write_text(json.dumps(original_data))
    original_contents = settings_path.read_bytes()

    def fail_if_written(*_args: object, **_kwargs: object) -> None:
        """Fail if check mode reaches the JSON writer."""
        pytest.fail("manage_hook_json check mode should not write")

    monkeypatch.setattr(config_hook_groups, "write_json_if_changed", fail_if_written)

    changed, data = common.manage_hook_json(
        FakeModule(check_mode=True),
        str(settings_path),
        event="Stop",
        matcher="Bash",
        desired_hook={"type": "command", "command": "lint", "timeout": 60},
        state="present",
        identity_keys=("type", "command"),
    )

    assert_is(changed, True, "manage_hook_json check mode should report change")
    assert_equal(
        data,
        {
            "hooks": {
                "Stop": [
                    {
                        "matcher": "Bash",
                        "hooks": [
                            {"type": "command", "command": "lint", "timeout": 60}
                        ],
                    }
                ]
            }
        },
        "manage_hook_json check mode should return the planned update",
    )
    assert_equal(
        settings_path.read_bytes(),
        original_contents,
        "manage_hook_json check mode should preserve existing file bytes",
    )


def test_manage_hook_json_adds_updates_and_removes_hook(
    fake_module: FakeModule,
    settings_path: Path,
) -> None:
    """manage_hook_json should add, update, and remove hook entries."""
    changed, data = common.manage_hook_json(
        fake_module,
        str(settings_path),
        event="Stop",
        matcher="Bash",
        desired_hook={"type": "command", "command": "lint", "timeout": 30},
        state="present",
        identity_keys=("type", "command"),
    )

    assert_is(changed, True, "manage_hook_json should create hook")
    assert_equal(
        data["hooks"]["Stop"][0]["matcher"],
        "Bash",
        "manage_hook_json should set matcher",
    )
    assert_equal(
        data["hooks"]["Stop"][0]["hooks"],
        [{"type": "command", "command": "lint", "timeout": 30}],
        "manage_hook_json should add desired hook",
    )

    changed, data = common.manage_hook_json(
        fake_module,
        str(settings_path),
        event="Stop",
        matcher="Bash",
        desired_hook={"type": "command", "command": "lint", "timeout": 60},
        state="present",
        identity_keys=("type", "command"),
    )

    assert_is(changed, True, "manage_hook_json should update existing hook")
    assert_equal(
        data["hooks"]["Stop"][0]["hooks"][0]["timeout"],
        60,
        "manage_hook_json should update timeout",
    )

    changed, data = common.manage_hook_json(
        fake_module,
        str(settings_path),
        event="Stop",
        matcher="Bash",
        desired_hook={"type": "command", "command": "lint"},
        state="absent",
        identity_keys=("type", "command"),
    )

    assert_is(changed, True, "manage_hook_json should remove existing hook")
    assert_equal(data, {}, "manage_hook_json should prune empty hook roots")
