#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Cursor CLI Model Context Protocol server definitions.

This Ansible module creates, updates, or removes Cursor MCP server
configuration in user-scoped ``~/.cursor/mcp.json`` files or project-scoped
``.cursor/mcp.json`` files. Cursor CLI uses the same MCP configuration as the
editor, so these entries are discovered by the ``agent`` binary.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    mcp_server_params as _mcp_server_params,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    mcp_server_schema as _mcp_server_schema,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.mcp_common import (
    make_transport_validator,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
        ConfigurationMapping,
        ConfigurationValue,
    )

DOCUMENTATION = r"""
---
module: cursor_cli_mcp
short_description: Manage Cursor CLI MCP server definitions
version_added: "1.0.0"
description:
  - Manage Cursor MCP servers in C(~/.cursor/mcp.json) or project C(.cursor/mcp.json)
    files.
  - Cursor CLI discovers the same MCP configuration as the Cursor editor.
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
    choices: [stdio, http, sse]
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
      - URL for C(http) or C(sse) servers.
    type: str
  headers:
    description:
      - HTTP headers for C(http) or C(sse) servers.
    type: dict
    default: {}
  extra:
    description:
      - Additional raw keys to merge into the MCP server definition.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Configure a user Cursor stdio MCP server
  df12.agent_configs.cursor_cli_mcp:
    name: repo-tools
    scope: user
    transport: stdio
    command: /usr/local/bin/repo-tools-mcp
    args:
      - --stdio
    env:
      LOG_LEVEL: info

- name: Configure a project Cursor HTTP MCP server
  df12.agent_configs.cursor_cli_mcp:
    name: internal-api
    scope: project
    project_dir: /srv/my-repo
    transport: http
    url: https://mcp.internal.example/v1
    headers:
      Authorization: "Bearer ${env:INTERNAL_MCP_TOKEN}"
"""

RETURN = r"""
path:
  description: Managed Cursor MCP config path.
  returned: always
  type: str
server:
  description: Effective server definition.
  returned: when state == 'present'
  type: dict
"""


_SENSITIVE_KEYS = {"env", "headers"}


def _redact_server(server: ConfigurationMapping) -> ConfigurationMapping:
    """Return a copy of the server dict with sensitive keys replaced by 'REDACTED'.

    Returns
    -------
    ConfigurationMapping
        A copy of the server mapping with sensitive values replaced by the
        redaction marker.
    """
    return {
        k: ("REDACTED" if k in _SENSITIVE_KEYS and v else v) for k, v in server.items()
    }


_SUPPORTED_TRANSPORTS = ("stdio", "http", "sse")
_STDIO_FIELDS = _mcp_server_params.TransportFields(
    fields={"command": "command", "args": "args", "env": "env"},
    defaults={"args": [], "env": {}},
)
_REMOTE_FIELDS = _mcp_server_params.TransportFields(
    fields={"url": "url", "headers": "headers"},
    transport_key="type",
    defaults={"headers": {}},
)


class CursorCliMcpServerParams(typ.TypedDict):
    """MCP server parameters read by this module's pure helpers.

    Every key is optional because the helpers are reachable with a partial
    mapping: ``validate_server_definition_params`` decides at runtime which
    keys a given transport requires.  ``env``, ``headers``, and ``extra`` stay
    open mappings, and ``args`` is a JSON value list, because an MCP server
    definition carries provider-specific JSON whose shape the module does not
    own.
    """

    transport: typ.NotRequired[str | None]
    command: typ.NotRequired[str | None]
    args: typ.NotRequired[list[ConfigurationValue] | None]
    env: typ.NotRequired[ConfigurationMapping | None]
    url: typ.NotRequired[str | None]
    headers: typ.NotRequired[ConfigurationMapping | None]
    extra: typ.NotRequired[ConfigurationMapping | None]


validate_server_definition_params = make_transport_validator(
    supported_transports=_SUPPORTED_TRANSPORTS,
    url_required_message="url is required when transport is http or sse",
)


def build_server_definition(params: CursorCliMcpServerParams) -> ConfigurationMapping:
    """Build the Cursor MCP server definition from plain parameters.

    Parameters
    ----------
    params : CursorCliMcpServerParams
        Module parameters describing an MCP server.

    Returns
    -------
    ConfigurationMapping
        Effective server definition with ``None`` values removed.
    """
    validate_server_definition_params(params)
    return _mcp_server_schema.build_mcp_server_payload(
        params,
        stdio_fields=_STDIO_FIELDS,
        remote_fields=_REMOTE_FIELDS,
    )


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str", "required": True},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
            "project_dir": {"type": "path"},
            "path": {"type": "path"},
            "transport": {"type": "str", "choices": ["stdio", "http", "sse"]},
            "command": {"type": "str"},
            "args": {"type": "list", "elements": "str", "default": []},
            "env": {"type": "dict", "default": {}},
            "url": {"type": "str"},
            "headers": {"type": "dict", "default": {}},
            "extra": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    try:
        path = _agent_config_common.resolve_scoped_config_path(
            path=module.params.get("path"),
            scope=module.params["scope"],
            project_dir=module.params.get("project_dir"),
            user_path="~/.cursor/mcp.json",
            project_relative_path=str(Path(".cursor") / ("mcp.json")),
        )
    except ValueError as exc:
        module.fail_json(msg=str(exc))

    params = typ.cast("CursorCliMcpServerParams", module.params)
    desired: ConfigurationMapping | None = None
    if module.params["state"] == "present":
        try:
            desired = build_server_definition(params)
        except ValueError as exc:
            module.fail_json(msg=str(exc))

    changed, data = _agent_config_common.manage_named_json_entry(
        module=module,
        path=path,
        root_key="mcpServers",
        name=module.params["name"],
        desired=desired,
        state=module.params["state"],
    )

    result = {
        "changed": changed,
        "path": path,
        "scope": module.params["scope"],
        "name": module.params["name"],
    }
    if module.params["state"] == "present":
        # ``manage_named_json_entry`` fails the module unless the root under
        # ``mcpServers`` is a mapping, so the value below is the mapping it just
        # managed.
        servers = typ.cast("ConfigurationMapping", data.get("mcpServers") or {})
        server = servers.get(module.params["name"], desired)
        result["server"] = _redact_server(typ.cast("ConfigurationMapping", server))

    module.exit_json(**result)


if __name__ == "__main__":
    main()
