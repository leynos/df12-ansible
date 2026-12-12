#!/usr/bin/python
"""Manage DeepSeek-TUI Model Context Protocol server definitions.

This module performs read-modify-write updates on ``mcp.json`` under the shared
sibling configuration lock, so cooperative same-host processes take turns
instead of losing each other's updates. The lock does not protect files shared
over NFS or writers that ignore it, and the reported state transition is
derived from the document read under that lock.
"""

import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_validators as _validators,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    deepseek_tui_mcp_definition as _deepseek_tui_mcp_definition,
)

DOCUMENTATION = r"""
---
module: deepseek_tui_mcp
short_description: Manage DeepSeek-TUI MCP server definitions
version_added: "1.0.0"
description:
  - Manage DeepSeek-TUI MCP server definitions in C(~/.deepseek/mcp.json) or
    C(.deepseek/mcp.json).
  - DeepSeek-TUI v0.8.24 reads C(servers) and also accepts C(mcpServers); this module
    writes the native C(servers) key.
options:
  name:
    description:
      - MCP server name.
    type: str
    required: true
  state:
    description:
      - Whether the MCP server should exist.
    type: str
    choices: [present, absent]
    default: present
  scope:
    description:
      - Configuration scope.
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project).
    type: path
  path:
    description:
      - Exact C(mcp.json) path to manage.
      - Overrides C(scope) and C(project_dir).
    type: path
  transport:
    description:
      - MCP transport type.
    type: str
    choices: [stdio, http]
  command:
    description:
      - Executable used for C(stdio) servers.
    type: str
  args:
    description:
      - Arguments for C(stdio) servers.
    type: list
    elements: str
    default: []
  env:
    description:
      - Environment variables for C(stdio) servers.
    type: dict
    default: {}
  url:
    description:
      - URL for C(http) servers.
    type: str
  disabled:
    description:
      - Whether the server is disabled.
    type: bool
  enabled:
    description:
      - Whether the server is enabled.
    type: bool
  required:
    description:
      - Whether startup validation should fail when this server cannot initialise.
    type: bool
  connect_timeout:
    description:
      - Per-server connection timeout in seconds.
    type: int
  execute_timeout:
    description:
      - Per-server tool execution timeout in seconds.
    type: int
  read_timeout:
    description:
      - Per-server read timeout in seconds.
    type: int
  enabled_tools:
    description:
      - Optional allow-list of tool names.
    type: list
    elements: str
  disabled_tools:
    description:
      - Optional deny-list of tool names.
    type: list
    elements: str
  extra:
    description:
      - Additional raw keys to merge into the MCP server definition.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Configure a DeepSeek-TUI stdio MCP server
  df12.agent_configs.deepseek_tui_mcp:
    name: repo-tools
    transport: stdio
    command: /usr/local/bin/repo-tools-mcp
    args:
      - --stdio

- name: Configure a project DeepSeek-TUI HTTP MCP server
  df12.agent_configs.deepseek_tui_mcp:
    name: internal-api
    scope: project
    project_dir: /srv/my-repo
    transport: http
    url: http://localhost:3000/mcp
"""

RETURN = r"""
path:
  description: Managed configuration path.
  returned: always
  type: str
server:
  description: Effective server definition.
  returned: when state == 'present'
  type: dict
"""

ARGUMENT_SPEC: dict = {
    "name": {"type": "str", "required": True},
    "state": {
        "type": "str",
        "choices": ["present", "absent"],
        "default": "present",
    },
    "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
    "project_dir": {"type": "path"},
    "path": {"type": "path"},
    "transport": {"type": "str", "choices": ["stdio", "http"]},
    "command": {"type": "str"},
    "args": {"type": "list", "elements": "str", "default": []},
    "env": {"type": "dict", "default": {}},
    "url": {"type": "str"},
    "disabled": {"type": "bool"},
    "enabled": {"type": "bool"},
    "required": {"type": "bool"},
    "connect_timeout": {"type": "int"},
    "execute_timeout": {"type": "int"},
    "read_timeout": {"type": "int"},
    "enabled_tools": {"type": "list", "elements": "str"},
    "disabled_tools": {"type": "list", "elements": "str"},
    "extra": {"type": "dict", "default": {}},
}

REQUIRED_IF: list = [
    ["state", "present", ["transport"]],
    ["transport", "stdio", ["command"]],
    ["transport", "http", ["url"]],
]


# Where this resource lives, and how a failed resolution is reported.
MCP_LOCATIONS = _agent_config_common.ScopedConfigLocations(
    user_path="~/.deepseek/mcp.json",
    project_relative_path=str(Path(".deepseek") / "mcp.json"),
    subject="DeepSeek-TUI MCP path",
    addressed_by=("name", "scope"),
)


def _build_desired_server(module: AnsibleModule) -> dict[str, typ.Any] | None:
    """Build the desired server definition; return None for state=absent.

    Returns
    -------
    dict[str, Any] | None
        The desired server mapping, or None when the requested state is
        absent.
    """

    def build() -> dict[str, typ.Any]:
        """Validate and assemble the server the present state stores.

        Returns
        -------
        dict[str, Any]
            The server definition the present state stores.
        """
        _deepseek_tui_mcp_definition.validate_present_server_params(module.params)
        server_params = _deepseek_tui_mcp_definition.ServerParams(
            transport=module.params["transport"],
            command=module.params.get("command"),
            args=module.params.get("args") or [],
            env=module.params.get("env") or {},
            url=module.params.get("url"),
            disabled=module.params.get("disabled"),
            enabled=module.params.get("enabled"),
            required=module.params.get("required"),
            connect_timeout=module.params.get("connect_timeout"),
            execute_timeout=module.params.get("execute_timeout"),
            read_timeout=module.params.get("read_timeout"),
            enabled_tools=module.params.get("enabled_tools"),
            disabled_tools=module.params.get("disabled_tools"),
            extra=module.params.get("extra") or {},
        )
        return _deepseek_tui_mcp_definition.build_server_definition(server_params)

    return _validators.require_present(module, build=build)


class _McpResultOptions(typ.TypedDict):
    """Inputs for formatting a DeepSeek MCP result."""

    changed: bool
    existed_before: bool
    path: str
    data: dict[str, typ.Any]
    desired: dict[str, typ.Any] | None


def _assemble_result(
    module: AnsibleModule,
    **options: typ.Unpack[_McpResultOptions],
) -> dict[str, typ.Any]:
    """Assemble the module result dictionary.

    Returns
    -------
    dict[str, Any]
        The Ansible result mapping, including the final change state and
        resource details.
    """
    changed = options["changed"]
    existed_before = options["existed_before"]
    path = options["path"]
    data = options["data"]
    desired = options["desired"]
    result: dict[str, typ.Any] = {
        "changed": changed,
        "path": path,
        "scope": module.params["scope"],
        "name": module.params["name"],
        "state_transition": _agent_config_common._state_transition(
            changed=changed,
            existed_before=existed_before,
            state=module.params["state"],
        ),
    }
    if module.params["state"] == "present":
        result["server"] = data.get("servers", {}).get(module.params["name"], desired)
    return result


def main() -> None:
    """Run the Ansible module.

    Raises
    ------
    OSError
        If the locked read cannot inspect the configuration. The module has
        already reported the failure through ``fail_with_io_error`` by the time
        it propagates.
    """
    module = AnsibleModule(
        argument_spec=ARGUMENT_SPEC,
        required_if=REQUIRED_IF,
        supports_check_mode=True,
    )

    path = _agent_config_common.resolve_scoped_config_or_fail(
        module, locations=MCP_LOCATIONS
    )
    desired = _build_desired_server(module)
    try:
        outcome = _agent_config_common.manage_named_json_entry_with_prior(
            module=module,
            path=path,
            root_key="servers",
            name=module.params["name"],
            desired=desired,
            state=module.params["state"],
        )
    except OSError as exc:
        # The locked read can fail where the document cannot be read at all,
        # such as a permission error. That is an I/O failure at the module
        # boundary, not a traceback, and it must name the file and the cause.
        _agent_config_common.fail_with_io_error(
            module, "manage_named_json_entry", path, exc
        )
        raise

    result = _assemble_result(
        module,
        changed=outcome.changed,
        existed_before=outcome.existed_before,
        path=path,
        data=outcome.data,
        desired=desired,
    )
    _agent_config_common.log_operation(
        module,
        "deepseek_tui_mcp",
        action=result["state_transition"],
        path=path,
        name=module.params["name"],
        scope=module.params["scope"],
        state=module.params["state"],
        changed=outcome.changed,
    )
    module.exit_json(**result)


if __name__ == "__main__":
    main()
