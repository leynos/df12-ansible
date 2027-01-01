"""Tests for the manage_named_toml_entry registry helper.

Run them with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_manage_named_toml_entry.py
"""

from __future__ import annotations

import json
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_rollback,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
)
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st


def test_manage_named_toml_entry_preserves_operator_formatting(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """A registry write must retain comments, ordering, and unrelated tables."""
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "# operator banner comment\n"
        "[env]\n"
        'EDITOR = "vim"  # inline note\n'
        "\n"
        "[mcp_servers.existing]\n"
        'command = "keep-me"\n',
        encoding="utf-8",
    )

    changed, data = common.manage_named_toml_entry(
        module=fake_module,
        path=str(config_path),
        root_key="mcp_servers",
        name="added",
        desired={"command": "node", "args": ["server.js"]},
        state="present",
    )

    rendered = config_path.read_text(encoding="utf-8")
    assert changed, "adding a new registry entry should report a change"
    # Keep focused partial-output checks rather than snapshotting unrelated tables.
    # See site issue 281.
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "# operator banner comment" in rendered, "banner comment must survive"
    assert "# inline note" in rendered, "inline comment must survive"
    assert "[mcp_servers.existing]" in rendered, "unrelated entry must survive"
    assert "[mcp_servers.added]" in rendered, "new entry must be written"
    # The returned mapping must be plain, JSON-serializable data.
    serialised = json.dumps(data)
    assert json.loads(serialised) == data, "returned data must round-trip through JSON"
    assert data["mcp_servers"]["added"]["command"] == "node", "wrong command"


def test_manage_named_toml_entry_is_idempotent(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """A second identical registry write must report no change."""
    config_path = tmp_path / "config.toml"
    desired = {"command": "node", "args": ["server.js"]}

    first_changed, _data = common.manage_named_toml_entry(
        module=fake_module,
        path=str(config_path),
        root_key="mcp_servers",
        name="added",
        desired=desired,
        state="present",
    )
    second_changed, _data = common.manage_named_toml_entry(
        module=fake_module,
        path=str(config_path),
        root_key="mcp_servers",
        name="added",
        desired=desired,
        state="present",
    )

    assert first_changed, "first write should create the entry"
    assert not second_changed, "identical second write should be idempotent"


def test_manage_named_toml_entry_absent_missing_parent_is_side_effect_free(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """Removing an entry from a missing file must not create its parent."""
    config_path = tmp_path / "missing" / "config.toml"

    changed, data = common.manage_named_toml_entry(
        module=fake_module,
        path=str(config_path),
        root_key="mcp_servers",
        name="repo",
        desired=None,
        state="absent",
    )

    assert not changed, "a missing absent-state entry should be unchanged"
    assert data == {}, "a missing file should produce an empty result"
    assert not config_path.parent.exists(), "absent state must not create parent dirs"
    assert not config_path.with_name("config.toml.lock").exists(), (
        "absent state must not create a sibling lock without its parent"
    )


def test_manage_named_toml_entry_absent_removes_entry(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """state=absent must delete the named entry and prune the empty root."""
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '# keep me\n[mcp_servers.gone]\ncommand = "x"\n', encoding="utf-8"
    )

    changed, data = common.manage_named_toml_entry(
        module=fake_module,
        path=str(config_path),
        root_key="mcp_servers",
        name="gone",
        desired=None,
        state="absent",
    )

    rendered = config_path.read_text(encoding="utf-8")
    assert changed, "removing an existing entry should report a change"
    assert "gone" not in rendered, "the named entry must be deleted"
    assert "mcp_servers" not in data, "the emptied root table must be pruned"
    assert "[mcp_servers" not in rendered, (
        "the emptied root table must be removed from the file on disk"
    )
    assert "# keep me" in rendered, "unrelated comments must survive removal"


def test_manage_named_toml_entry_check_mode_does_not_write(tmp_path: Path) -> None:
    """Check mode reports the change without touching the file on disk."""
    config_path = tmp_path / "config.toml"
    module = FakeModule(check_mode=True)

    changed, _data = common.manage_named_toml_entry(
        module=module,
        path=str(config_path),
        root_key="mcp_servers",
        name="added",
        desired={"command": "node"},
        state="present",
    )

    assert changed, "check mode must still report the pending change"
    assert not config_path.exists(), "check mode must not create the file"


def test_manage_named_toml_entry_reports_changed_on_legacy_block_only(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """Stripping the legacy block must report changed even on a no-op entry."""
    config_path = tmp_path / ".codex" / "config.toml"
    config_path.parent.mkdir()
    config_path.write_text(
        "# BEGIN ANSIBLE MANAGED BLOCK - sccache env\n"
        "[env]\n"
        'RUSTC_WRAPPER = "sccache"\n'
        "# END ANSIBLE MANAGED BLOCK - sccache env\n"
        "[mcp_servers.keep]\n"
        'command = "x"\n',
        encoding="utf-8",
    )

    # The entry already matches the desired value, so the only change is the
    # legacy block being stripped on load.
    changed, _data = common.manage_named_toml_entry(
        module=fake_module,
        path=str(config_path),
        root_key="mcp_servers",
        name="keep",
        desired={"command": "x"},
        state="present",
    )

    rendered = config_path.read_text(encoding="utf-8")
    assert changed, "stripping the legacy block must report changed=True"
    assert "BEGIN ANSIBLE MANAGED BLOCK" not in rendered, (
        "the legacy sccache block must be removed from the file"
    )
    assert "[mcp_servers.keep]" in rendered, "the existing entry must be retained"


@settings(
    max_examples=50,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    entries=st.dictionaries(
        keys=st.text(
            alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=12
        ),
        values=st.text(
            alphabet=st.characters(min_codepoint=32, max_codepoint=126), max_size=40
        ),
        min_size=1,
        max_size=6,
    )
)
def test_manage_named_toml_entry_preserves_banner_and_is_idempotent(
    tmp_path: Path, entries: dict[str, str]
) -> None:
    """For arbitrary entries, a leading comment survives and writes are idempotent.

    This property covers the two range-based invariants of the registry path —
    formatting preservation across diverse keys/values and write idempotency —
    that the example-based tests only sample.
    """
    config_path = tmp_path / "config.toml"
    config_path.write_text("# operator banner\n", encoding="utf-8")
    module = FakeModule()

    for name, value in entries.items():
        common.manage_named_toml_entry(
            module=module,
            path=str(config_path),
            root_key="mcp_servers",
            name=name,
            desired={"command": value},
            state="present",
        )

    rendered = config_path.read_text(encoding="utf-8")
    assert "# operator banner" in rendered, "the banner comment must always survive"

    # Re-applying the final entry with identical content must be a no-op.
    final_name, final_value = next(reversed(entries.items()))
    repeat_changed, _data = common.manage_named_toml_entry(
        module=module,
        path=str(config_path),
        root_key="mcp_servers",
        name=final_name,
        desired={"command": final_value},
        state="present",
    )
    assert repeat_changed is False, "an identical re-write must be idempotent"


@settings(
    max_examples=100,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    prior_content=st.text(
        alphabet=st.characters(whitelist_categories=("L", "N", "P", "Z")),
        max_size=512,
    ),
    new_content=st.text(
        alphabet=st.characters(whitelist_categories=("L", "N", "P", "Z")),
        max_size=512,
    ),
)
def test_restore_snapshot_always_returns_file_to_prior_state(
    tmp_path: Path, prior_content: str, new_content: str
) -> None:
    """Restoring a snapshot must return arbitrary prior content exactly.

    This exercises the rollback contract over a range of file states:
    whatever a successful subagent write leaves on disk, restoring the
    captured snapshot puts the earlier content back byte-for-byte under
    the same UTF-8 encoding.
    """
    assume(new_content != prior_content)
    target = tmp_path / "managed.toml"
    target.write_text(prior_content, encoding="utf-8")

    snapshot, error = file_rollback.snapshot_path(str(target))
    assert error is None, "expected snapshot_path to report no error"
    assert snapshot is not None, "expected snapshot_path to return a snapshot"
    # Simulate the successful first write that a failed registry update
    # must later undo.
    target.write_text(new_content, encoding="utf-8")

    restored, restore_error = file_rollback.restore_snapshot(snapshot)
    assert (restored, restore_error) == (True, None), (
        "expected restore_snapshot to report success"
    )

    assert target.read_text(encoding="utf-8") == prior_content, (
        "restore_snapshot must return the file to its exact prior content"
    )


@settings(
    max_examples=100,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    new_content=st.text(
        alphabet=st.characters(whitelist_categories=("L", "N", "P", "Z")),
        max_size=512,
    ),
)
def test_restore_snapshot_on_absent_prior_file_removes_new_file(
    tmp_path: Path, new_content: str
) -> None:
    """Restoring an absent-file snapshot must delete a later-created file.

    When the managed file did not exist before the operation, rollback
    must remove whatever a failed run created so no partial artefact
    survives.
    """
    target = tmp_path / "created.toml"

    snapshot, error = file_rollback.snapshot_path(str(target))
    assert error is None, "expected snapshot_path to report no error"
    assert snapshot is not None, "expected snapshot_path to return a snapshot"
    target.write_text(new_content, encoding="utf-8")

    restored, restore_error = file_rollback.restore_snapshot(snapshot)
    assert (restored, restore_error) == (True, None), (
        "expected restore_snapshot to report success"
    )

    assert not target.exists(), (
        "restore_snapshot must remove a file that was absent at snapshot time"
    )
