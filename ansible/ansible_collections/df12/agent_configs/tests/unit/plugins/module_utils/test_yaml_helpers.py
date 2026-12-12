"""Tests for the shared YAML rendering helper.

Run them with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_yaml_helpers.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
    assert_equal,
    assert_is,
)


@pytest.mark.parametrize(
    ("value", "escape"),
    [
        pytest.param("\x85", "\\N", id="next-line"),
        pytest.param("\u2028", "\\L", id="line-separator"),
        pytest.param("\u2029", "\\P", id="paragraph-separator"),
        pytest.param("before\x85after", "\\N", id="embedded-next-line"),
    ],
)
def test_dump_yaml_round_trips_unicode_line_breaks(value: str, escape: str) -> None:
    """Strings containing YAML line-break characters must survive a reload."""
    rendered = common.dump_yaml({"headers": {"x-token": value}})

    assert escape in rendered, (
        f"expected {escape!r} escape for {value!r}; rendered {rendered!r}"
    )
    assert yaml.safe_load(rendered) == {"headers": {"x-token": value}}, (
        f"round trip must preserve {value!r}; rendered {rendered!r}"
    )


def test_dump_yaml_keeps_plain_unicode_readable() -> None:
    """Ordinary non-ASCII text should still render without escapes."""
    rendered = common.dump_yaml({"name": "café"})

    assert rendered == "name: café\n", f"unexpected rendering {rendered!r}"


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("é", id="latin-accent"),
        pytest.param("🐇", id="emoji-astral-plane"),
        pytest.param("café \x85 naïve", id="mixed-text-and-line-break"),
    ],
)
def test_dump_yaml_round_trips_plain_unicode(value: str) -> None:
    """Ordinary non-ASCII text must reload exactly, not just render readably."""
    data = {"headers": {"null": value}, "name": value}

    rendered = common.dump_yaml(data)

    assert yaml.safe_load(rendered) == data, (
        f"round trip must preserve {value!r}; rendered {rendered!r}"
    )


def test_manage_named_yaml_entry_creates_updates_and_removes(
    tmp_path: Path,
) -> None:
    """manage_named_yaml_entry should create, update, and remove entries."""
    path = tmp_path / "settings.yaml"

    changed, data = common.manage_named_yaml_entry(
        FakeModule(),
        str(path),
        root_key="providers",
        name="repo",
        desired={"command": "old"},
        state="present",
    )

    assert_is(changed, True, "manage_named_yaml_entry should create missing entry")
    assert_equal(
        data,
        {"providers": {"repo": {"command": "old"}}},
        "manage_named_yaml_entry should return created data",
    )
    assert_equal(
        yaml.safe_load(path.read_text()),
        data,
        "manage_named_yaml_entry should write created data",
    )

    changed, _ = common.manage_named_yaml_entry(
        FakeModule(),
        str(path),
        root_key="providers",
        name="repo",
        desired={"command": "old"},
        state="present",
    )

    assert_is(changed, False, "manage_named_yaml_entry should be idempotent")

    changed, data = common.manage_named_yaml_entry(
        FakeModule(),
        str(path),
        root_key="providers",
        name="repo",
        desired=None,
        state="absent",
    )

    assert_is(changed, True, "manage_named_yaml_entry should remove existing entry")
    assert_equal(data, {}, "manage_named_yaml_entry should prune the emptied root key")
    assert_equal(
        yaml.safe_load(path.read_text()),
        {},
        "manage_named_yaml_entry should write removal",
    )


def test_manage_named_yaml_entry_check_mode_does_not_write(tmp_path: Path) -> None:
    """manage_named_yaml_entry should report check-mode changes without writes."""
    path = tmp_path / "settings.yaml"

    changed, data = common.manage_named_yaml_entry(
        FakeModule(check_mode=True),
        str(path),
        root_key="providers",
        name="repo",
        desired={"command": "mcp"},
        state="present",
    )

    assert_is(changed, True, "manage_named_yaml_entry check mode should report change")
    assert_equal(
        data,
        {"providers": {"repo": {"command": "mcp"}}},
        "manage_named_yaml_entry check mode should return desired data",
    )
    assert not path.exists(), "manage_named_yaml_entry check mode should not write file"
