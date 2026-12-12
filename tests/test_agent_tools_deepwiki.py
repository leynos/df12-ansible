"""Regression tests for the shared DeepWiki MCP server configuration."""

import typing as typ
from pathlib import Path

from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
DEEPWIKI_URL = "https://mcp.deepwiki.com/mcp"

CLIENT_TASKS: dict[str, str] = {
    "df12.agent_configs.codex_cli_mcp": "Configure Codex CLI MCP servers",
    "df12.agent_configs.claude_code_mcp": "Configure Claude Code MCP servers",
    "df12.agent_configs.cursor_cli_mcp": "Configure Cursor CLI MCP servers",
    "df12.agent_configs.factory_droid_mcp": "Configure Factory Droid MCP servers",
}


def _deepwiki_item(task_name: str) -> dict[str, object]:
    """Return the DeepWiki entry from a client MCP task's loop."""
    task = find_yaml_task(load_yaml_tasks(AGENT_TOOLS_TASKS), task_name)
    loop = typ.cast("list[dict[str, object]]", task["loop"])
    deepwiki = next((item for item in loop if item.get("name") == "deepwiki"), None)
    assert deepwiki is not None, f"{task_name!r} must configure DeepWiki"
    return deepwiki


def test_json_and_toml_clients_receive_deepwiki_over_http() -> None:
    """Codex, Claude, Cursor, and Factory Droid receive the remote server."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    for module_key, task_name in CLIENT_TASKS.items():
        task = find_yaml_task(tasks, task_name)
        module_args = typ.cast("dict[str, object]", task[module_key])
        assert module_args["url"] == "{{ item.url | default(omit) }}", (
            f"{task_name!r} must forward each remote MCP URL"
        )
        deepwiki = _deepwiki_item(task_name)
        assert deepwiki == {
            "name": "deepwiki",
            "transport": "http",
            "url": DEEPWIKI_URL,
        }, f"{task_name!r} must configure DeepWiki over HTTP"


def test_goose_receives_deepwiki_over_streamable_http() -> None:
    """Goose receives DeepWiki through its native Streamable HTTP shape."""
    task = find_yaml_task(
        load_yaml_tasks(AGENT_TOOLS_TASKS), "Configure goose MCP extensions"
    )
    module_args = typ.cast(
        "dict[str, object]", task["df12.agent_configs.goose_extension"]
    )
    assert module_args["uri"] == "{{ item.uri | default(omit) }}", (
        "the Goose task must forward each remote MCP URI"
    )
    loop = typ.cast("list[dict[str, object]]", task["loop"])
    deepwiki = next((item for item in loop if item.get("name") == "deepwiki"), None)
    assert deepwiki == {
        "name": "deepwiki",
        "type": "streamable_http",
        "uri": DEEPWIKI_URL,
    }, "the Goose task must configure DeepWiki over Streamable HTTP"
