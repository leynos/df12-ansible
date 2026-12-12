"""Test agent configuration hook modules."""

from __future__ import annotations

import dataclasses
import json
import tomllib
import types
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_hook,
    codex_cli_hook,
    deepseek_tui_mcp,
    deepseek_tui_skill,
    factory_droid_hook,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_idempotent_then_absent,
    assert_module_fails,
    run_module,
)

type HookValue = str | int | bool | dict[str, int]
type HookArguments = dict[str, HookValue]
type ExpectedHook = dict[str, HookValue]


class RequiredFieldArguments(typ.TypedDict):
    """Required present-state arguments shared by the tested modules."""

    name: str


@dataclasses.dataclass(frozen=True, slots=True)
class RequiredFieldCase:
    """One state=present required-field enforcement expectation."""

    module: types.ModuleType
    relative_path: str
    extra_args: RequiredFieldArguments
    missing_field: str


def test_codex_cli_hook_migrates_legacy_feature_flag(tmp_path: Path) -> None:
    """Verify Codex hook registration removes the deprecated feature flag."""
    hooks_path = tmp_path / "hooks.json"
    config_path = tmp_path / "config.toml"
    config_path.write_text("[features]\ncodex_hooks = true\n", encoding="utf-8")

    result = run_module(
        codex_cli_hook,
        {
            "path": str(hooks_path),
            "config_path": str(config_path),
            "event": "Stop",
            "command": "post-turn-quality-stop-hook",
            "agent_executable": "/bin/true",
        },
    )

    rendered = config_path.read_text(encoding="utf-8")
    parsed = tomllib.loads(rendered)
    assert result["changed"] is True, "expected result['changed'] to be True"
    assert parsed["features"] == {"hooks": True}, (
        "expected parsed['features'] to match expected output"
    )
    assert "codex_hooks" not in rendered, (
        "expected rendered not to contain 'codex_hooks'"
    )


def test_codex_cli_hook_preserves_a_sibling_features_subtable(
    tmp_path: Path,
) -> None:
    """Verify enabling the hooks flag leaves a sibling subtable's layout alone."""
    hooks_path = tmp_path / "hooks.json"
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[features]\nname = "old"\n\n[features.extra]\nvalue = 1\n\n[env]\nKEY = "v"\n',
        encoding="utf-8",
    )

    run_module(
        codex_cli_hook,
        {
            "path": str(hooks_path),
            "config_path": str(config_path),
            "event": "Stop",
            "command": "post-turn-quality-stop-hook",
            "agent_executable": "/bin/true",
        },
    )

    rendered = config_path.read_text(encoding="utf-8")
    assert tomllib.loads(rendered)["features"] == {
        "name": "old",
        "hooks": True,
        "extra": {"value": 1},
    }, "the sibling [features.extra] subtable should survive the flag write"
    assert "\n\n\n" not in rendered, (
        "re-assigning the existing [features] table makes TOMLKit emit a "
        f"stray blank line: {rendered!r}"
    )


@pytest.mark.parametrize(
    ("module", "extra_args", "expected_hook"),
    [
        (
            claude_code_hook,
            {"timeout": 30, "async": True, "shell": "bash", "if_condition": "true"},
            {
                "type": "command",
                "command": "run-checks",
                "timeout": 30,
                "async": True,
                "shell": "bash",
                "if": "true",
            },
        ),
        (
            factory_droid_hook,
            {"extra": {"timeout": 30}},
            {"type": "command", "command": "run-checks", "timeout": 30},
        ),
    ],
)
def test_json_hook_modules_create_idempotently_and_remove(
    tmp_path: Path,
    module,
    extra_args: HookArguments,
    expected_hook: ExpectedHook,
) -> None:
    """Verify JSON-hook modules create an entry, rerun idempotently, and remove it."""
    path = tmp_path / "settings.json"
    args = {
        "agent_executable": "/bin/sh",
        "path": str(path),
        "event": "Stop",
        "matcher": "Bash",
        "command": "run-checks",
        **extra_args,
    }

    result = run_module(module, args)

    assert result["changed"] is True, (
        f"expected result['changed'] to be True, got {result['changed']!r}"
    )
    assert result["hook"] == expected_hook, (
        f"expected result['hook'] to be {expected_hook!r}, got {result['hook']!r}"
    )
    settings = json.loads(path.read_text())
    assert settings["hooks"]["Stop"][0]["matcher"] == "Bash", (
        f"expected Stop hook matcher to be 'Bash', got {settings['hooks']['Stop'][0]['matcher']!r}"
    )
    assert settings["hooks"]["Stop"][0]["hooks"] == [expected_hook], (
        f"expected Stop hooks to be {[expected_hook]!r}, got {settings['hooks']['Stop'][0]['hooks']!r}"
    )

    assert_idempotent_then_absent(
        module,
        args,
        {
            "agent_executable": "/bin/sh",
            "path": str(path),
            "event": "Stop",
            "matcher": "Bash",
            "command": "run-checks",
            "state": "absent",
        },
    )
    absent_settings = json.loads(path.read_text())
    assert absent_settings == {}, (
        f"expected settings JSON to be empty after removal, got {absent_settings!r}"
    )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            RequiredFieldCase(
                module=deepseek_tui_mcp,
                relative_path="mcp.json",
                extra_args={"name": "repo-tools"},
                missing_field="transport",
            ),
            id="deepseek-tui-mcp",
        ),
        pytest.param(
            RequiredFieldCase(
                module=deepseek_tui_skill,
                relative_path="skills/repo-reviewer",
                extra_args={"name": "Repo reviewer"},
                missing_field="description",
            ),
            id="deepseek-tui-skill",
        ),
    ],
)
def test_present_state_enforces_required_fields(
    tmp_path: Path,
    case: RequiredFieldCase,
) -> None:
    """Verify modules enforce required_if fields for state=present."""
    args = {"path": str(tmp_path / case.relative_path), **case.extra_args}
    assert_module_fails(
        case.module,
        args,
        f"state is present but all of the following are missing: {case.missing_field}",
    )
