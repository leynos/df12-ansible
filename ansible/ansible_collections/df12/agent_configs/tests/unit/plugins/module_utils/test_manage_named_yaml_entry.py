"""Tests for the YAML named-entry helper."""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
    assert_equal,
    assert_is,
)


@dataclasses.dataclass(frozen=True, slots=True)
class _YamlEntryScenario:
    """Input/output bundle for YAML named-entry state-transition tests."""

    initial_data: dict[str, typ.Any]
    state: str
    name: str
    desired: dict[str, typ.Any] | None
    expected_changed: bool
    expected_data: dict[str, typ.Any]


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param(
            _YamlEntryScenario(
                initial_data={"mcpServers": {"repo": {"command": "mcp"}}},
                state="present",
                name="repo",
                desired={"command": "mcp"},
                expected_changed=False,
                expected_data={"mcpServers": {"repo": {"command": "mcp"}}},
            ),
            id="present_noop_when_entry_matches",
        ),
        pytest.param(
            _YamlEntryScenario(
                initial_data={"mcpServers": {"repo": {"command": "old"}}},
                state="present",
                name="repo",
                desired={"command": "new"},
                expected_changed=True,
                expected_data={"mcpServers": {"repo": {"command": "new"}}},
            ),
            id="present_updates_different_entry",
        ),
        pytest.param(
            _YamlEntryScenario(
                initial_data={"mcpServers": {"repo": {"command": "mcp"}}},
                state="absent",
                name="repo",
                desired=None,
                expected_changed=True,
                expected_data={},
            ),
            id="absent_prunes_empty_root",
        ),
        pytest.param(
            _YamlEntryScenario(
                initial_data={"mcpServers": {"other": {"command": "mcp"}}},
                state="absent",
                name="repo",
                desired=None,
                expected_changed=False,
                expected_data={"mcpServers": {"other": {"command": "mcp"}}},
            ),
            id="absent_missing_name_is_noop",
        ),
        pytest.param(
            _YamlEntryScenario(
                initial_data={},
                state="absent",
                name="repo",
                desired=None,
                expected_changed=False,
                expected_data={},
            ),
            id="absent_missing_root_is_noop",
        ),
    ],
)
def test_manage_named_yaml_entry_state_transitions(
    fake_module: FakeModule,
    tmp_path: Path,
    scenario: _YamlEntryScenario,
) -> None:
    """YAML named-entry mutations preserve existing state semantics."""
    config_path = tmp_path / "settings.yml"
    config_path.write_text(
        common.dump_yaml(scenario.initial_data),
        encoding="utf-8",
    )

    changed, data = common.manage_named_yaml_entry(
        fake_module,
        str(config_path),
        root_key="mcpServers",
        name=scenario.name,
        desired=scenario.desired,
        state=scenario.state,
    )

    assert_is(changed, scenario.expected_changed, "YAML changed flag")
    assert_equal(data, scenario.expected_data, "data")
    assert_equal(common.load_yaml_file(fake_module, str(config_path)), data, "file")


@dataclasses.dataclass(frozen=True, slots=True)
class _YamlCheckModeScenario:
    """Input/output bundle for YAML named-entry check-mode tests."""

    state: str
    name: str
    desired: dict[str, typ.Any] | None
    expected_data: dict[str, typ.Any]


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param(
            _YamlCheckModeScenario(
                state="present",
                name="repo",
                desired={"command": "new"},
                expected_data={"mcpServers": {"repo": {"command": "new"}}},
            ),
            id="present",
        ),
        pytest.param(
            _YamlCheckModeScenario(
                state="absent",
                name="repo",
                desired=None,
                expected_data={},
            ),
            id="absent",
        ),
    ],
)
def test_manage_named_yaml_entry_check_mode_reports_without_writing(
    fake_module: FakeModule,
    tmp_path: Path,
    scenario: _YamlCheckModeScenario,
) -> None:
    """Check mode reports YAML changes while leaving the file untouched."""
    fake_module.check_mode = True
    config_path = tmp_path / "settings.yml"
    original_data = {"mcpServers": {"repo": {"command": "old"}}}
    config_path.write_text(common.dump_yaml(original_data), encoding="utf-8")

    changed, data = common.manage_named_yaml_entry(
        fake_module,
        str(config_path),
        root_key="mcpServers",
        name=scenario.name,
        desired=scenario.desired,
        state=scenario.state,
    )

    assert_is(changed, True, "check mode must report pending YAML changes")
    assert_equal(data, scenario.expected_data, "data")
    assert_equal(
        common.load_yaml_file(fake_module, str(config_path)),
        original_data,
        "file",
    )
