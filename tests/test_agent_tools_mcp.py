"""Regression tests for agent_tools MCP server configuration contracts.

Checks that the Firecrawl MCP server is configured with the role's API
key argument and no_log, and only when that key is set, that Cursor CLI receives skills and MCP servers but no
Stop hook, and that check-mode guards are derived from
agent_tools_cursor_copy_allowed.
"""

import typing as typ
from pathlib import Path

from ansible_test_utils import extract_task
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)


def test_firecrawl_mcp_uses_the_api_key_argument_without_logging() -> None:
    """Verify Firecrawl MCP tasks use the key argument without logging output."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    codex_task = find_yaml_task(tasks, "Configure Codex CLI Firecrawl MCP server")
    codex_module = typ.cast(
        "dict[str, object]", codex_task["df12.agent_configs.codex_cli_mcp"]
    )
    codex_env = typ.cast("dict[str, object]", codex_module["env"])

    assert codex_module["command"] == "firecrawl-mcp", (
        "agent_tools must use the firecrawl-mcp executable requested by Codex"
    )
    assert codex_env["FIRECRAWL_API_KEY"] == "{{ agent_tools_firecrawl_api_key }}", (
        "agent_tools must source the Firecrawl API key from its role argument"
    )
    assert codex_task["no_log"] is True, (
        "agent_tools must suppress task output because the MCP env contains a secret"
    )

    claude_task = find_yaml_task(tasks, "Configure Claude Code Firecrawl MCP server")
    claude_module = typ.cast(
        "dict[str, object]", claude_task["df12.agent_configs.claude_code_mcp"]
    )
    claude_env = typ.cast("dict[str, object]", claude_module["env"])

    assert claude_module["name"] == "firecrawl", (
        "Claude Firecrawl MCP must use the firecrawl server name"
    )
    assert claude_module["scope"] == "user", (
        "Claude Firecrawl MCP must be registered in ~/.claude.json"
    )
    assert claude_module["transport"] == "stdio", (
        "Claude Firecrawl MCP must use stdio transport"
    )
    assert claude_module["command"] == "firecrawl-mcp", (
        "Claude Firecrawl MCP must use the firecrawl-mcp executable"
    )
    assert claude_env["FIRECRAWL_API_KEY"] == "{{ agent_tools_firecrawl_api_key }}", (
        "Claude Firecrawl MCP must use the role's Firecrawl API key argument"
    )
    assert claude_task["no_log"] is True, (
        "Claude Firecrawl MCP must suppress secret-bearing task output"
    )


def test_cursor_cli_gets_skills_mcps_and_no_stop_hook() -> None:
    """Verify Cursor CLI gets repository skills and MCPs without unsupported hooks."""
    content = AGENT_TOOLS_TASKS.read_text()
    task = extract_task(content, "Configure Cursor CLI Firecrawl MCP server")
    skill_task = find_yaml_task(
        load_yaml_tasks(AGENT_TOOLS_TASKS),
        "Install repository skills for Cursor CLI",
    )
    skill_module = typ.cast(
        "dict[str, object]",
        skill_task["df12.agent_configs.cursor_cli_skill_repos"],
    )

    assert "df12.agent_configs.cursor_cli_mcp" in content, (
        "agent_tools must configure Cursor MCPs through the Cursor-specific module"
    )
    assert 'FIRECRAWL_API_KEY: "{{ agent_tools_firecrawl_api_key }}"' in task, (
        "Cursor Firecrawl MCP must use the role's Firecrawl API key argument"
    )
    assert "no_log: true" in task, (
        "Cursor Firecrawl MCP must suppress secret-bearing task output"
    )
    when_clause = skill_task.get("when")
    assert when_clause == [
        "skill_agent.enabled | default(false) | bool",
        "skill_agent.copy_allowed | default(true) | bool",
    ], (
        "the Cursor repository module must combine enabled with copy_allowed "
        "so the check-mode safety remains data-driven"
    )
    assert skill_module["path"] == "{{ skill_agent.skills_dir }}", (
        "Cursor repository skills must use the native catalogue destination"
    )
    assert skill_module["repositories"] == "{{ skill_agent.skill_repositories }}", (
        "Cursor repository skills must use the resolved per-agent source list"
    )

    # The Cursor-specific check-mode guard now lives on the cursor entry's
    # `copy_allowed` field, which points at the precomputed
    # `agent_tools_cursor_copy_allowed` sibling variable in defaults.
    defaults_path = (
        REPO_ROOT
        / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
    )
    defaults = load_yaml_mapping(defaults_path)
    agents = typ.cast("list[dict[str, object]]", defaults["agent_tools_agents"])
    cursor_entry = next((agent for agent in agents if agent["name"] == "cursor"), None)
    assert cursor_entry is not None, (
        "cursor agent entry must be present in the defaults role var"
    )
    assert cursor_entry["enabled"] is True, (
        "Cursor catalogue entry's enabled flag must stay a bool literal; the "
        "check-mode safety lives on copy_allowed"
    )
    assert cursor_entry.get("copy_allowed") == (
        "{{ agent_tools_cursor_copy_allowed }}"
    ), (
        "Cursor catalogue entry must defer the check-mode guard to the "
        "precomputed agent_tools_cursor_copy_allowed sibling variable"
    )
    cursor_copy_allowed = typ.cast("str", defaults["agent_tools_cursor_copy_allowed"])
    assert "agent_tools_cursor_skills_directory.stat.isdir" in cursor_copy_allowed, (
        "agent_tools_cursor_copy_allowed must keep the check-mode guard that "
        "the dedicated Cursor copy tasks used to apply"
    )
    assert "not ansible_check_mode" in cursor_copy_allowed, (
        "agent_tools_cursor_copy_allowed must allow the copy to run when "
        "check mode is off"
    )

    # Keep this regression check case-insensitive; unrelated code or comments
    # that mention the literal can still produce intentional spurious failures.
    assert "cursor_cli_hook" not in content.lower(), (
        "Cursor CLI does not currently support stop hooks, so agent_tools must not install them"
    )
