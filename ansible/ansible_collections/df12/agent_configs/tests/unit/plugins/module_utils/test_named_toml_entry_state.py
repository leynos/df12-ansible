"""Test TOML root validation and named-entry state transitions."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
        FakeModule,
    )


def test_validate_toml_root_returns_a_placeholder_for_a_missing_root() -> None:
    """An absent root table is returned without being inserted into the document.

    ``_validate_toml_root`` is a query: the manager attaches the returned
    placeholder when it is about to write, so the document it was given stays
    untouched here.
    """
    data: dict[str, object] = {}
    root, root_existed = common._validate_toml_root(data, "agents", "x.toml")
    assert root == {}, "an absent root should be returned as an empty table"
    assert "agents" not in data, "the query must not insert the placeholder"
    assert root_existed is False, "a synthesised root must report it did not exist"


def test_validate_toml_root_returns_existing_root() -> None:
    """An existing root table is returned unchanged."""
    data = {"agents": {"scribe": {"x": 1}}}
    root, root_existed = common._validate_toml_root(data, "agents", "x.toml")
    assert root == {"scribe": {"x": 1}}, "the existing root table must be returned"
    assert root is data["agents"], "the document's own table must be returned"
    assert root_existed is True, "a pre-existing root must report it existed"


def test_validate_toml_root_rejects_non_mapping_document() -> None:
    """A non-mapping document raises ``TypeError`` without an Ansible module."""
    bad_document: object = []
    with pytest.raises(TypeError) as exc:
        common._validate_toml_root(bad_document, "agents", "x.toml")
    assert str(exc.value) == "Expected TOML root object in x.toml", (
        f"expected the root-shape message, got {exc.value!r}"
    )


def test_validate_toml_root_rejects_non_mapping_root() -> None:
    """A non-mapping value at the root key raises ``TypeError``."""
    bad_root: object = {"agents": []}
    with pytest.raises(TypeError) as exc:
        common._validate_toml_root(bad_root, "agents", "x.toml")
    assert str(exc.value) == "Expected 'agents' to be a table in x.toml", (
        f"expected the table-shape message, got {exc.value!r}"
    )


def test_manage_named_toml_entry_creates_a_missing_root_on_disk(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """A present write into an absent root table persists the root on disk.

    ``_validate_toml_root`` returns the placeholder root without inserting it,
    so this guards the manager's attachment step: without it the entry would
    be applied to a detached table and never reach the file.
    """
    config_path = tmp_path / "config.toml"

    changed, data = common.manage_named_toml_entry(
        module=fake_module,
        path=str(config_path),
        root_key="mcp_servers",
        name="added",
        desired={"command": "node"},
        state="present",
    )

    assert changed is True, "creating the entry should report a change"
    rendered = config_path.read_text(encoding="utf-8")
    assert "[mcp_servers.added]" in rendered, (
        "the created root table must be written to disk"
    )
    assert data["mcp_servers"]["added"]["command"] == "node", (
        "the returned document must hold the created root and entry"
    )


def test_apply_named_toml_entry_state_present_adds_and_is_idempotent() -> None:
    """Present state writes a new entry and reports no change when unchanged."""
    data: dict[str, object] = {"agents": {}}
    root = data["agents"]

    added = common._apply_named_toml_entry_state(
        data,
        root,
        root_existed=True,
        root_key="agents",
        name="scribe",
        desired={"x": 1},
        state="present",
    )
    assert added is True, "adding a new entry should report a change"
    assert root["scribe"] == {"x": 1}, "the desired entry must be written"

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
