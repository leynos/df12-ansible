#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Claude Code Model Context Protocol server definitions.

This Ansible module creates, updates, or removes Claude Code MCP server
configuration in user-scoped ``~/.claude.json`` files or project-scoped
``.mcp.json`` files. Use it to provision repeatable integrations for stdio,
HTTP, or Server-Sent Events transports with parameters such as ``name``,
``scope``, ``transport``, ``command``, ``args``, ``env``, ``url``, ``headers``,
and ``headers_helper``.

.. warning::
   ``claude_code_mcp`` performs a non-atomic read-modify-write on
   ``~/.claude.json``.  When two or more Ansible plays or tasks target
   the same host and file concurrently, last-write wins and changes may
   be silently lost.  Set ``serial: 1`` on any play that invokes this
   module against the same host, or serialise tasks via an explicit
   dependency chain.

Example playbook task::

    - name: Configure a project stdio MCP server
      df12.agent_configs.claude_code_mcp:
        name: repo-tools
        scope: project
        project_dir: /srv/my-repo
        transport: stdio
        command: /usr/local/bin/repo-tools-mcp
        args:
          - --stdio
"""

from __future__ import annotations

import typing as typ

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
module: claude_code_mcp
short_description: Manage Claude Code MCP server definitions
version_added: "1.0.0"
description:
  - Manage Claude Code MCP servers in C(~/.claude.json) or project C(.mcp.json) files.
  - C(claude_code_mcp) performs a non-atomic read-modify-write on C(~/.claude.json).
  - When two or more Ansible plays or tasks target the same file concurrently,
    last-write wins and changes may be silently lost.
  - >-
    Operators must set C(serial: 1) on any play that runs this module against
    the same host concurrently, or serialise tasks with a dependency chain.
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
      - C(project) writes to C(.mcp.json).
      - C(user) writes to C(~/.claude.json).
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project).
    type: path
  path:
    description:
      - Exact config file to manage.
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
  headers_helper:
    description:
      - Optional headers helper command supported by Claude Code HTTP MCP definitions.
    type: str
  extra:
    description:
      - Additional raw keys to merge into the MCP server definition.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Configure a shared Claude Code stdio MCP server
  df12.agent_configs.claude_code_mcp:
    name: repo-tools
    scope: project
    project_dir: /srv/my-repo
    transport: stdio
    command: /usr/local/bin/repo-tools-mcp
    args:
      - --stdio
    env:
      LOG_LEVEL: info

- name: Configure a user-scoped Claude Code HTTP MCP server
  df12.agent_configs.claude_code_mcp:
    name: stripe
    scope: user
    transport: http
    url: https://mcp.stripe.com
    headers:
      X-Env: prod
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


_SUPPORTED_TRANSPORTS = ("stdio", "http", "sse")
_STDIO_FIELDS = _mcp_server_params.TransportFields(
    fields={"command": "command", "args": "args", "env": "env"},
    defaults={"args": [], "env": {}},
)
_REMOTE_FIELDS = _mcp_server_params.TransportFields(
    fields={
        "url": "url",
        "headers": "headers",
        "headersHelper": "headers_helper",
    },
    transport_key="type",
    defaults={"headers": {}},
)


class ClaudeCodeMcpServerParams(typ.TypedDict):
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
    headers_helper: typ.NotRequired[str | None]
    extra: typ.NotRequired[ConfigurationMapping | None]


validate_server_definition_params = make_transport_validator(
    supported_transports=_SUPPORTED_TRANSPORTS,
    url_required_message="url is required when transport is http or sse",
)


def build_server_definition(params: ClaudeCodeMcpServerParams) -> ConfigurationMapping:
    """Build the Claude Code MCP server definition from plain parameters.

    Parameters
    ----------
    params : ClaudeCodeMcpServerParams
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
            "headers_helper": {"type": "str"},
            "extra": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    state = module.params["state"]
    try:
        path = _agent_config_common.resolve_scoped_config_path(
            path=module.params.get("path"),
            scope=module.params["scope"],
            project_dir=module.params.get("project_dir"),
            user_path="~/.claude.json",
            project_relative_path=".mcp.json",
        )
    except ValueError as exc:
        module.fail_json(msg=str(exc))

    params = typ.cast("ClaudeCodeMcpServerParams", module.params)
    desired: ConfigurationMapping | None = None
    if state == "present":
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
        state=state,
    )

    result = {
        "changed": changed,
        "path": path,
        "scope": module.params["scope"],
        "name": module.params["name"],
    }
    if state == "present":
        # ``manage_named_json_entry`` fails the module unless the root under
        # ``mcpServers`` is a mapping, so the value below is the mapping it just
        # managed.
        servers = typ.cast("ConfigurationMapping", data.get("mcpServers") or {})
        result["server"] = servers.get(module.params["name"], desired)

    module.exit_json(**result)


if __name__ == "__main__":
    main()
