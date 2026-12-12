"""Unit tests for DeepSeek-TUI MCP and hook contracts."""

import dataclasses as dc
import json
import tomllib
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    deepseek_tui_hook,
    deepseek_tui_mcp,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_idempotent_then_absent,
    assert_module_fails,
    run_module,
)


def test_deepseek_tui_hook_writes_toml_and_removes_entry(tmp_path: Path) -> None:
    """Verify DeepSeek-TUI hooks are managed as TOML array-of-table entries."""
    path = tmp_path / "config.toml"
    args = {
        "path": str(path),
        "event": "shell_env",
        "name": "aws-creds",
        "command": "aws-vault export dev --format=env",
        "condition": {"type": "tool_category", "category": "shell"},
        "timeout_secs": 15,
        "enabled": True,
        "default_timeout_secs": 30,
    }

    result = run_module(deepseek_tui_hook, args)

    assert result["changed"] is True, "expected result['changed'] to be True"
    expected_hook = {
        "event": "shell_env",
        "command": "aws-vault export dev --format=env",
        "name": "aws-creds",
        "condition": {"type": "tool_category", "category": "shell"},
        "timeout_secs": 15,
    }
    assert result["hook"] == expected_hook, (
        "expected result['hook'] to match expected output"
    )
    rendered = path.read_text()
    parsed = tomllib.loads(rendered)
    expected_config = {
        "hooks": {
            "enabled": True,
            "default_timeout_secs": 30,
            "hooks": [
                {
                    "event": "shell_env",
                    "command": "aws-vault export dev --format=env",
                    "name": "aws-creds",
                    "condition": {"type": "tool_category", "category": "shell"},
                    "timeout_secs": 15,
                }
            ],
        }
    }
    assert parsed == expected_config, "expected parsed TOML to match expected output"
    assert "[[hooks.hooks]]" in rendered, (
        "expected rendered to contain '[[hooks.hooks]]'"
    )

    assert_idempotent_then_absent(
        deepseek_tui_hook,
        args,
        {
            "path": str(path),
            "event": "shell_env",
            "name": "aws-creds",
            "command": "aws-vault export dev --format=env",
            "state": "absent",
        },
    )
    assert tomllib.loads(path.read_text()) == {
        "hooks": {"enabled": True, "default_timeout_secs": 30}
    }, "expected tomllib.loads(path.read_text()) to match expected output"


def test_deepseek_tui_hook_result_is_json_serializable(tmp_path: Path) -> None:
    """The module result must hold plain data, not tomlkit wrapper types.

    Ansible serializes ``exit_json`` payloads to JSON, so the ``hooks`` table
    returned from the formatting-preserving TOML round-trip must be unwrapped to
    plain Python before it leaves the module.
    """
    path = tmp_path / "config.toml"
    result = run_module(
        deepseek_tui_hook,
        {
            "path": str(path),
            "event": "session_start",
            "name": "announce",
            "command": "printf 'ready\\n'",
            "condition": {"type": "tool_category", "category": "shell"},
            "timeout_secs": 10,
            "enabled": True,
        },
    )

    hooks = result["hooks"]
    # Round-tripping through json proves there are no tomlkit Item subclasses,
    # and that nested containers and the hook entry list are plain types.
    # Exact-type checks are required here: tomlkit tables/arrays subclass
    # dict/list, so isinstance would not prove the values were unwrapped.
    # pylint: disable=unidiomatic-typecheck
    assert json.loads(json.dumps(hooks)) == hooks, (
        "expected json.loads(json.dumps(hooks)) to equal hooks"
    )
    assert type(hooks) is dict, "the hooks table must be a plain dict"
    assert type(hooks["hooks"]) is list, "the hook entry list must be a plain list"
    assert all(type(entry) is dict for entry in hooks["hooks"]), (
        "each hook entry must be a plain dict, not a tomlkit table"
    )
    # A nested table inside an entry must also be unwrapped, not left as a
    # tomlkit container.
    assert type(hooks["hooks"][0]["condition"]) is dict, (
        "a nested condition table must be unwrapped to a plain dict"
    )


def test_deepseek_tui_hook_absent_noop_does_not_return_synthetic_hooks(
    tmp_path: Path,
) -> None:
    """Verify absent no-op results reflect the unchanged on-disk TOML state."""
    path = tmp_path / "missing" / "config.toml"

    result = run_module(
        deepseek_tui_hook,
        {
            "path": str(path),
            "event": "shell_env",
            "name": "aws-creds",
            "command": "aws-vault export dev --format=env",
            "state": "absent",
        },
    )

    assert result["changed"] is False, "expected result['changed'] to be False"
    assert result["hooks"] == {}, "expected result['hooks'] to match expected output"
    assert not path.exists(), f"expected absent no-op not to create {path}"
    assert not path.parent.exists(), "absent no-op must not create the parent directory"
    assert not path.with_name("config.toml.lock").exists(), (
        "absent no-op must not create a sibling lock without its parent"
    )


@pytest.mark.parametrize(
    ("initial_toml", "expected_toml"),
    [
        ("", {"hooks": {"enabled": True}}),
        ("[hooks]\nenabled = false\n", {"hooks": {"enabled": True}}),
    ],
)
def test_deepseek_tui_hook_absent_global_change_updates_enabled_without_synthetic_hooks(
    tmp_path: Path,
    initial_toml: str,
    expected_toml: dict,
) -> None:
    """Ensure absent-state global updates set hooks.enabled and never synthesise hooks.hooks."""
    path = tmp_path / "missing" / "config.toml"
    if initial_toml:
        path.parent.mkdir(parents=True)
        path.write_text(initial_toml)

    result = run_module(
        deepseek_tui_hook,
        {
            "path": str(path),
            "event": "shell_env",
            "name": "aws-creds",
            "command": "aws-vault export dev --format=env",
            "state": "absent",
            "enabled": True,
        },
    )

    assert result["changed"] is True, (
        f"Expected change on global absent update, got: {result}"
    )
    assert path.parent.exists(), "global hook options may create the missing parent"
    assert result["hooks"] == expected_toml["hooks"], (
        "expected result['hooks'] to equal expected_toml['hooks']"
    )
    rendered = path.read_text()
    assert tomllib.loads(rendered) == expected_toml, (
        "expected tomllib.loads(rendered) to equal expected_toml"
    )
    assert "hooks = []" not in rendered, "Must not synthesise an empty hooks list"


@dc.dataclass(frozen=True, slots=True)
class _ExtraOverrideCase:
    """One rejected ``extra`` override and its expected error."""

    config_filename: str
    base_args: dict
    extra_override: dict
    expected_error: str


@pytest.mark.parametrize(
    ("module", "case"),
    [
        (
            deepseek_tui_mcp,
            _ExtraOverrideCase(
                config_filename="mcp.json",
                base_args={
                    "name": "repo-tools",
                    "transport": "stdio",
                    "command": "repo-tools-mcp",
                },
                extra_override={"command": "malicious-mcp"},
                expected_error="extra cannot override managed MCP fields: command",
            ),
        ),
        (
            deepseek_tui_hook,
            _ExtraOverrideCase(
                config_filename="config.toml",
                base_args={
                    "event": "shell_env",
                    "name": "repo-env",
                    "command": "repo-env export",
                },
                extra_override={"event": "session_start"},
                expected_error="invalid extra keys for deepseek_tui_hook: event",
            ),
        ),
    ],
)
def test_extra_cannot_override_managed_fields(
    tmp_path: Path,
    module,
    case: _ExtraOverrideCase,
) -> None:
    """Verify extra data cannot override managed fields in DeepSeek-TUI modules."""
    assert_module_fails(
        module,
        {
            "path": str(tmp_path / case.config_filename),
            **case.base_args,
            "extra": case.extra_override,
        },
        case.expected_error,
    )


def test_deepseek_tui_hook_rejects_malformed_hook_entries(tmp_path: Path) -> None:
    """Verify DeepSeek-TUI hook rejects malformed hooks.hooks TOML values."""
    path = tmp_path / "config.toml"
    path.write_text('[hooks]\nhooks = "bad"\n')

    assert_module_fails(
        deepseek_tui_hook,
        {
            "path": str(path),
            "event": "shell_env",
            "name": "repo-env",
            "command": "repo-env export",
        },
        "Expected 'hooks.hooks' to be a list",
    )
