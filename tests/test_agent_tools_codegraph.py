"""Regression tests for the shared CodeGraph MCP server configuration.

The suite protects the configuration contract shared by the managed agent
clients. It catches drift in the MCP server name, stdio transport, executable
and argument list without requiring a host provision or a running MCP server. Run it from the repository root with::

    uv run pytest tests/test_agent_tools_codegraph.py
"""

import typing as typ
from pathlib import Path

from jinja2 import Environment
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
AGENT_TOOLS_LAUNCHER_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/codegraph_launcher.yml"
)
MCP_CLI_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/mcp_cli/defaults/main.yml"
)
CODEGRAPH_SERVER = {
    "name": "codegraph",
    "transport": "stdio",
    "command": "{{ agent_tools_codegraph_launcher_path }}",
    "args": [],
    "env": {"CODEGRAPH_ENGINE": "1"},
}
GOOSE_CODEGRAPH_SERVER = {
    "name": "codegraph",
    "cmd": "{{ agent_tools_codegraph_launcher_path }}",
    "args": [],
    "envs": {"CODEGRAPH_ENGINE": "1"},
}
CLIENT_TASKS: dict[str, str] = {
    "df12.agent_configs.codex_cli_mcp": "Configure Codex CLI MCP servers",
    "df12.agent_configs.claude_code_mcp": "Configure Claude Code MCP servers",
    "df12.agent_configs.cursor_cli_mcp": "Configure Cursor CLI MCP servers",
    "df12.agent_configs.factory_droid_mcp": "Configure Factory Droid MCP servers",
}


def _codegraph_item(task_name: str) -> dict[str, object]:
    """Return the CodeGraph entry from a client MCP task's loop."""
    task = find_yaml_task(load_yaml_tasks(AGENT_TOOLS_TASKS), task_name)
    loop = typ.cast("list[dict[str, object]]", task["loop"])
    codegraph = next((item for item in loop if item.get("name") == "codegraph"), None)
    assert codegraph is not None, f"{task_name!r} must configure CodeGraph"
    return codegraph


def test_json_and_toml_clients_receive_codegraph_over_stdio() -> None:
    """Protect the JSON/TOML client CodeGraph MCP contract.

    Codex, Claude Code, Cursor CLI and Factory Droid must forward the shared
    CodeGraph entry as a stdio server with the ``codegraph-mcp`` executable
    and an empty argument list. The test passes when every client task keeps
    the command and argument forwarding expressions and renders that exact
    entry.

    """
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    for module_key, task_name in CLIENT_TASKS.items():
        task = find_yaml_task(tasks, task_name)
        module_args = typ.cast("dict[str, object]", task[module_key])
        assert module_args["command"] == "{{ item.command | default(omit) }}", (
            f"{task_name!r} must forward each local MCP command"
        )
        assert module_args["args"] == "{{ item.args | default(omit) }}", (
            f"{task_name!r} must forward each local MCP argument list"
        )
        assert module_args["env"] == "{{ item.env | default(omit) }}", (
            f"{task_name!r} must forward each local MCP environment"
        )
        assert _codegraph_item(task_name) == CODEGRAPH_SERVER, (
            f"{task_name!r} must configure CodeGraph over stdio"
        )


def test_goose_receives_codegraph_over_stdio() -> None:
    """Protect Goose's native CodeGraph extension contract.

    Goose must represent CodeGraph with its native ``cmd`` field while
    retaining stdio's empty argument list. The test passes when the Goose
    task renders ``codegraph-mcp`` and no additional arguments.

    """
    task = find_yaml_task(
        load_yaml_tasks(AGENT_TOOLS_TASKS), "Configure goose MCP extensions"
    )
    module_args = typ.cast(
        "dict[str, object]", task["df12.agent_configs.goose_extension"]
    )
    assert module_args["args"] == "{{ item.args | default(omit) }}", (
        "the Goose task must forward each local MCP argument list"
    )
    loop = typ.cast("list[dict[str, object]]", task["loop"])
    codegraph = next((item for item in loop if item.get("name") == "codegraph"), None)
    assert codegraph == GOOSE_CODEGRAPH_SERVER, (
        "the Goose task must configure CodeGraph over stdio"
    )


def test_non_default_launcher_path_is_shared_by_every_client() -> None:
    """A shared path override reaches the agent clients and the mcp CLI."""
    custom_path = "/opt/managed tools/codegraph-mcp"
    renderer = Environment()
    commands = [
        _codegraph_item(task_name)["command"] for task_name in CLIENT_TASKS.values()
    ]
    goose_task = find_yaml_task(
        load_yaml_tasks(AGENT_TOOLS_TASKS), "Configure goose MCP extensions"
    )
    goose_loop = typ.cast("list[dict[str, object]]", goose_task["loop"])
    goose_codegraph = next(
        entry for entry in goose_loop if entry.get("name") == "codegraph"
    )
    mcp_cli_servers = typ.cast(
        "dict[str, object]", load_yaml_mapping(MCP_CLI_DEFAULTS)["mcp_cli_servers"]
    )
    mcp_cli_codegraph = typ.cast("dict[str, object]", mcp_cli_servers["codegraph"])
    launcher_copy = find_yaml_task(
        load_yaml_tasks(AGENT_TOOLS_LAUNCHER_TASKS),
        "Install managed CodeGraph MCP launcher",
    )
    copy_arguments = typ.cast(
        "dict[str, object]", launcher_copy["ansible.builtin.copy"]
    )
    assert copy_arguments["dest"] == "{{ agent_tools_codegraph_launcher_path }}", (
        "launcher installation must consume the same overridable path as clients"
    )
    commands.extend([
        goose_codegraph["cmd"],
        mcp_cli_codegraph["command"],
    ])

    rendered = [
        renderer.from_string(typ.cast("str", command)).render(
            agent_tools_codegraph_launcher_path=custom_path,
            # The site maps the shared path onto the mcp CLI role's variable.
            mcp_cli_codegraph_launcher_path=custom_path,
        )
        for command in commands
    ]

    assert rendered == [custom_path] * len(commands), (
        "all configured client families must render the same non-default guard path"
    )


def test_runtime_client_configuration_rejects_standalone_mode() -> None:
    """Require the role to reject client configuration without the daemon."""
    task = find_yaml_task(
        load_yaml_tasks(AGENT_TOOLS_TASKS),
        "Require managed CodeGraph daemon for MCP clients",
    )
    assert task["ansible.builtin.assert"] == {
        "that": "agent_tools_use_codegraph_daemon | bool",
        "fail_msg": (
            "[codegraph-daemon-standalone-clients-unsupported] CodeGraph MCP "
            "clients require codegraph-engine.service and its managed socket. "
            "Set agent_tools_use_codegraph_daemon=true when an external "
            "supervisor owns the same service contract."
        ),
    }, "standalone CodeGraph mode must fail with the stable pre-client diagnostic"
    assert task["when"] == "agent_tools_run_runtime_config | bool", (
        "the standalone-mode assertion must run before managed client writes"
    )
