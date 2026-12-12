"""Tests for validating and mutating named TOML root tables."""

from __future__ import annotations

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)


def test_validate_toml_root_leaves_missing_root_unmodified() -> None:
    """Validation reports a missing root without inserting it into the document."""
    data: dict[str, object] = {}
    root, root_existed = common._validate_toml_root(
        data, "agents", "/etc/agent-test.toml"
    )
    assert root == {}, "an absent root must produce an unattached placeholder"
    assert not data, "validation must not insert a root into the document"
    assert root_existed is False, "a missing root must report that it did not exist"


def test_validate_toml_root_returns_existing_root() -> None:
    """An existing root table is returned unchanged."""
    data = {"agents": {"scribe": {"x": 1}}}
    root, root_existed = common._validate_toml_root(
        data, "agents", "/etc/agent-test.toml"
    )
    assert isinstance(root, dict), "an existing root must be a mapping"
    assert root == {"scribe": {"x": 1}}, "the existing root table must be returned"
    assert root_existed is True, "a pre-existing root must report it existed"


def test_validate_toml_root_rejects_non_mapping_document() -> None:
    """A non-mapping parsed document raises a domain type error."""
    with pytest.raises(TypeError, match="Expected TOML root object"):
        common._validate_toml_root([], "agents", "/etc/agent-test.toml")


def test_validate_toml_root_rejects_non_mapping_root() -> None:
    """A non-mapping root value raises a domain type error."""
    with pytest.raises(TypeError, match="Expected 'agents' to be a table"):
        common._validate_toml_root({"agents": []}, "agents", "/etc/agent-test.toml")


def test_apply_named_toml_entry_state_present_mutates_root_and_is_idempotent() -> None:
    """Present state mutates a validated root; the caller attaches it."""
    data: dict[str, object] = {}
    root, root_existed = common._validate_toml_root(
        data, "agents", "/etc/agent-test.toml"
    )

    added = common._apply_named_toml_entry_state(
        data,
        root,
        root_existed=root_existed,
        root_key="agents",
        name="scribe",
        desired={"x": 1},
        state="present",
    )
    assert added is True, "adding a new entry should report a change"
    assert root["scribe"] == {"x": 1}, "the desired entry must be written"
    assert not data, "the helper leaves attachment to the document owner"
    data["agents"] = root

    unchanged = common._apply_named_toml_entry_state(
        data,
        root,
        root_existed=True,
        root_key="agents",
        name="scribe",
        desired={"x": 1},
        state="present",
    )
    assert unchanged is False, "an identical entry should report no change"


@pytest.mark.parametrize(
    ("entry_present", "root_existed", "expected_change"),
    [(True, True, True), (False, True, True), (False, False, False)],
    ids=["remove-last-entry", "prune-existing-empty-root", "discard-synthetic-root"],
)
def test_apply_named_toml_entry_state_absent_prunes_root(
    entry_present: bool, root_existed: bool, expected_change: bool
) -> None:
    """Pruning reports persisted removal while a synthetic empty root is a no-op."""
    root: dict[str, object] = {"scribe": {"x": 1}} if entry_present else {}
    data: dict[str, object] = {"agents": root}
    changed = common._apply_named_toml_entry_state(
        data,
        root,
        root_existed=root_existed,
        root_key="agents",
        name="scribe",
        desired=None,
        state="absent",
    )
    assert changed is expected_change, "only persisted removals report changes"
    assert "agents" not in data, "all empty roots must be pruned"
