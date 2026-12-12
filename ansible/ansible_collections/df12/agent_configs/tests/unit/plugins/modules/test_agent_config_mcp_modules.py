"""Test MCP agent configuration modules."""

from __future__ import annotations

import dataclasses
import json
import types
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_mcp,
    codex_cli_mcp,
    cursor_cli_mcp,
    deepseek_tui_mcp,
    factory_droid_mcp,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    _redact_module_result,
    assert_idempotent_then_absent,
    assert_module_fails,
    run_module,
)

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion

type McpPayloadValue = str | int | bool | list[str] | dict[str, str]
type McpPayload = dict[str, McpPayloadValue]


@dataclasses.dataclass(frozen=True, slots=True)
class JsonMcpModuleCase:
    """One JSON-MCP module create/idempotent/remove expectation."""

    module: types.ModuleType
    args: McpPayload
    root_key: str
    expected_file: McpPayload


@dataclasses.dataclass(frozen=True, slots=True)
class ProjectScopedMcpCase:
    """One MCP module project-scoped path resolution expectation."""

    module: types.ModuleType
    config_dir: str
    root_key: str
    url: str
    expected_server: McpPayload


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            JsonMcpModuleCase(
                module=claude_code_mcp,
                args={
                    "name": "repo-tools",
                    "transport": "stdio",
                    "command": "mcp-context-pack",
                    "args": ["--stdio"],
                    "env": {"LOG": "info"},
                },
                root_key="mcpServers",
                expected_file={
                    "command": "mcp-context-pack",
                    "args": ["--stdio"],
                    "env": {"LOG": "info"},
                },
            ),
            id="claude-code-mcp",
        ),
        pytest.param(
            JsonMcpModuleCase(
                module=factory_droid_mcp,
                args={
                    "name": "repo-tools",
                    "transport": "http",
                    "url": "https://mcp.example.test",
                    "headers": {"X-Test": "1"},
                    "disabled": True,
                    "disabled_tools": ["danger"],
                },
                root_key="mcpServers",
                expected_file={
                    "type": "http",
                    "url": "https://mcp.example.test",
                    "headers": {"X-Test": "1"},
                    "disabled": True,
                    "disabledTools": ["danger"],
                },
            ),
            id="factory-droid-mcp",
        ),
        pytest.param(
            JsonMcpModuleCase(
                module=cursor_cli_mcp,
                args={
                    "name": "repo-tools",
                    "transport": "stdio",
                    "command": "mcp-context-pack",
                    "args": ["--stdio"],
                    "env": {"LOG": "info"},
                },
                root_key="mcpServers",
                expected_file={
                    "command": "mcp-context-pack",
                    "args": ["--stdio"],
                    "env": {"LOG": "info"},
                },
            ),
            id="cursor-cli-mcp",
        ),
        pytest.param(
            JsonMcpModuleCase(
                module=deepseek_tui_mcp,
                args={
                    "name": "repo-tools",
                    "transport": "stdio",
                    "command": "mcp-context-pack",
                    "args": ["--stdio"],
                    "env": {"LOG": "info"},
                    "required": True,
                    "enabled_tools": ["status"],
                    "disabled_tools": ["danger"],
                },
                root_key="servers",
                expected_file={
                    "transport": "stdio",
                    "command": "mcp-context-pack",
                    "args": ["--stdio"],
                    "env": {"LOG": "info"},
                    "required": True,
                    "enabled_tools": ["status"],
                    "disabled_tools": ["danger"],
                },
            ),
            id="deepseek-tui-mcp",
        ),
    ],
)
def test_json_mcp_modules_create_idempotently_and_remove(
    tmp_path: Path,
    case: JsonMcpModuleCase,
    snapshot: SnapshotAssertion,
) -> None:
    """Verify JSON-MCP modules create an entry, rerun idempotently, and remove it."""
    path = tmp_path / "mcp.json"
    args = {"path": str(path), **case.args}

    result = run_module(case.module, args)

    assert _redact_module_result(result, tmp_path) == snapshot, (
        "expected created JSON MCP module result to match snapshot"
    )
    stored = case.expected_file
    rendered_json = json.loads(path.read_text())
    expected_json = {case.root_key: {"repo-tools": stored}}
    assert rendered_json == expected_json, (
        f"expected rendered JSON to be {expected_json!r}, got {rendered_json!r}"
    )

    rerun_result = run_module(case.module, args)
    assert _redact_module_result(rerun_result, tmp_path) == snapshot, (
        "expected idempotent JSON MCP module result to match snapshot"
    )
    absent_result = run_module(
        case.module,
        {"name": "repo-tools", "path": str(path), "state": "absent"},
    )
    assert _redact_module_result(absent_result, tmp_path) == snapshot, (
        "expected removed JSON MCP module result to match snapshot"
    )
    absent_json = json.loads(path.read_text())
    assert absent_json == {}, (
        f"expected rendered JSON to be empty after removal, got {absent_json!r}"
    )


def test_claude_code_mcp_manages_user_firecrawl_idempotently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify Claude user-scope MCP persistence preserves existing config."""
    home = tmp_path / "home"
    home.mkdir()
    claude_config = home / ".claude.json"
    claude_config.write_text(
        json.dumps({
            "theme": "dark",
            "mcpServers": {
                "context_pack": {
                    "command": "mcp-context-pack",
                    "env": {"CONTEXT_PACK_LOG": "info"},
                }
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(home))

    args = {
        "name": "firecrawl",
        "scope": "user",
        "transport": "stdio",
        "command": "firecrawl-mcp",
        "env": {"FIRECRAWL_API_KEY": "test-api-key"},
    }

    result = run_module(claude_code_mcp, args)

    assert result["changed"] is True, "the first write must report changed=True"
    assert result["path"] == str(claude_config), (
        "the first write must return the user-scope Claude configuration path"
    )
    rendered = json.loads(claude_config.read_text())
    expected_config = {
        "theme": "dark",
        "mcpServers": {
            "context_pack": {
                "command": "mcp-context-pack",
                "env": {"CONTEXT_PACK_LOG": "info"},
            },
            "firecrawl": {
                "command": "firecrawl-mcp",
                "args": [],
                "env": {"FIRECRAWL_API_KEY": "test-api-key"},
            },
        },
    }
    assert rendered == expected_config, (
        "the full rendered Claude configuration must preserve the existing server "
        "and add the firecrawl server"
    )

    rerun_result = run_module(claude_code_mcp, args)
    assert rerun_result["changed"] is False, (
        "the idempotent rerun must report changed=False"
    )


def test_codex_cli_mcp_writes_toml_and_removes_entry(tmp_path: Path) -> None:
    """Verify Codex CLI MCP writes a TOML server entry and removes it again."""
    path = tmp_path / "config.toml"
    args = {
        "name": "repo-tools",
        "path": str(path),
        "transport": "stdio",
        "command": "mcp-context-pack",
        "args": ["--stdio"],
        "env": {"LOG": "info"},
        "startup_timeout_sec": 20,
    }

    result = run_module(codex_cli_mcp, args)

    assert result["changed"] is True, (
        f"expected result['changed'] to be True, got {result['changed']!r}"
    )
    assert result["server"]["command"] == "mcp-context-pack", (
        f"expected server command to be 'mcp-context-pack', got {result['server']['command']!r}"
    )
    rendered = path.read_text()
    # Keep focused partial-output checks rather than snapshotting unrelated fields.
    # See site issue 281.
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "[mcp_servers.repo-tools]" in rendered, (
        "expected rendered TOML to include repo-tools MCP table"
    )
    assert 'command = "mcp-context-pack"' in rendered, (
        "expected rendered TOML to include mcp-context-pack command"
    )
    assert "startup_timeout_sec = 20" in rendered, (
        "expected rendered TOML to include startup timeout"
    )

    assert_idempotent_then_absent(
        codex_cli_mcp,
        args,
        {"name": "repo-tools", "path": str(path), "state": "absent"},
    )
    rendered_after_absent = path.read_text()
    # Removing the sole registry entry leaves an empty TOML document, which the
    # formatting-preserving writer renders as an empty file.
    assert not rendered_after_absent, (
        f"expected TOML file to be empty after removal, got {rendered_after_absent!r}"
    )


def test_codex_cli_mcp_rejects_non_table_registry_root(tmp_path: Path) -> None:
    """A scalar ``mcp_servers`` entry fails the module with the domain message.

    ``_validate_toml_root`` is a pure helper that raises ``TypeError`` rather
    than calling ``fail_json``; this asserts the ``main()`` translation still
    reports the identical operator-facing message.
    """
    config_path = tmp_path / "config.toml"
    config_path.write_text('mcp_servers = "not-a-table"\n', encoding="utf-8")

    assert_module_fails(
        codex_cli_mcp,
        {
            "name": "repo-tools",
            "path": str(config_path),
            "transport": "stdio",
            "command": "mcp-context-pack",
        },
        "Expected 'mcp_servers' to be a table",
    )
    assert config_path.read_text(encoding="utf-8") == 'mcp_servers = "not-a-table"\n', (
        "a rejected registry root must not be rewritten"
    )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            ProjectScopedMcpCase(
                module=cursor_cli_mcp,
                config_dir=".cursor",
                root_key="mcpServers",
                url="https://mcp.example.test",
                expected_server={
                    "type": "http",
                    "url": "https://mcp.example.test",
                    "headers": {},
                },
            ),
            id="cursor-cli-mcp",
        ),
        pytest.param(
            ProjectScopedMcpCase(
                module=deepseek_tui_mcp,
                config_dir=".deepseek",
                root_key="servers",
                url="http://localhost:3000/mcp",
                expected_server={
                    "transport": "http",
                    "url": "http://localhost:3000/mcp",
                },
            ),
            id="deepseek-tui-mcp",
        ),
    ],
)
def test_mcp_module_resolves_project_scoped_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: ProjectScopedMcpCase,
    snapshot: SnapshotAssertion,
) -> None:
    """Verify MCP modules resolve project-scoped config paths and write correct JSON."""
    project_dir = tmp_path / "repo"
    project_dir.mkdir()

    result = run_module(
        case.module,
        {
            "name": "repo-tools",
            "scope": "project",
            "project_dir": str(project_dir),
            "transport": "http",
            "url": case.url,
        },
    )

    assert _redact_module_result(result, tmp_path) == snapshot, (
        "expected project-scoped MCP module result to match snapshot"
    )
    rendered = json.loads((project_dir / case.config_dir / "mcp.json").read_text())
    assert rendered == {case.root_key: {"repo-tools": case.expected_server}}, (
        "expected rendered to match expected output"
    )

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    user_result = run_module(
        case.module,
        {
            "name": "repo-tools",
            "scope": "user",
            "transport": "http",
            "url": case.url,
        },
    )

    expected_user_path = home / case.config_dir / "mcp.json"
    assert _redact_module_result(user_result, tmp_path) == snapshot, (
        "expected user-scoped MCP module result to match snapshot"
    )
    rendered_user = json.loads(expected_user_path.read_text())
    assert rendered_user == {case.root_key: {"repo-tools": case.expected_server}}, (
        "expected rendered_user to match expected output"
    )
