#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Codex CLI Model Context Protocol server definitions.

This Ansible module creates, updates, or removes Codex CLI MCP server
configuration in user-scoped ``~/.codex/config.toml`` files or project-scoped
``.codex/config.toml`` files. Use it to provision repeatable stdio or HTTP MCP
integrations with parameters such as ``name``, ``scope``, ``transport``,
``command``, ``args``, ``env``, ``env_vars``, ``cwd``, ``url``,
``bearer_token_env_var``, ``http_headers``, ``enabled_tools``, and ``extra``.

Example playbook task::

    - name: Configure a project Codex stdio MCP server
      df12.agent_configs.codex_cli_mcp:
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
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    codex_mcp_server as _codex_mcp_server,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.codex_types import (
    CodexCliMcpServerParams as CodexCliMcpServerParams,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
        ConfigurationMapping,
        TomlMapping,
    )

__all__ = ["CodexCliMcpServerParams"]

DOCUMENTATION = r"""
---
module: codex_cli_mcp
short_description: Manage Codex CLI MCP server definitions
version_added: "1.0.0"
description:
  - Manage Codex CLI MCP server definitions in C(~/.codex/config.toml) or
    C(.codex/config.toml).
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
      - Exact C(config.toml) path to manage.
      - Overrides C(scope) and C(project_dir).
    type: path
  transport:
    description:
      - MCP transport type.
      - Codex infers the transport from the fields written.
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
  env:
    description:
      - Explicit environment variables for C(stdio) servers.
    type: dict
    default: {}
  env_vars:
    description:
      - Environment variable names to inherit for C(stdio) servers.
    type: list
    elements: str
  cwd:
    description:
      - Working directory for C(stdio) servers.
    type: path
  url:
    description:
      - URL for C(http) servers.
    type: str
  bearer_token_env_var:
    description:
      - Environment variable containing the bearer token for C(http) servers.
    type: str
  http_headers:
    description:
      - Static headers for C(http) servers.
    type: dict
    default: {}
  env_http_headers:
    description:
      - Mapping of header names to environment variable names for C(http) servers.
    type: dict
    default: {}
  startup_timeout_sec:
    description:
      - Optional startup timeout.
    type: int
  tool_timeout_sec:
    description:
      - Optional per-tool timeout.
    type: int
  enabled:
    description:
      - Whether the server is enabled.
    type: bool
  required:
    description:
      - Whether the server is required.
    type: bool
  enabled_tools:
    description:
      - Optional allow-list of tools.
    type: list
    elements: str
  disabled_tools:
    description:
      - Optional deny-list of tools.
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
- name: Configure a project Codex stdio MCP server
  df12.agent_configs.codex_cli_mcp:
    name: repo-tools
    scope: project
    project_dir: /srv/my-repo
    transport: stdio
    command: /usr/local/bin/repo-tools-mcp
    args: [--stdio]
    env:
      LOG_LEVEL: info

- name: Configure a user Codex HTTP MCP server
  df12.agent_configs.codex_cli_mcp:
    name: internal-api
    scope: user
    transport: http
    url: https://mcp.internal.example/v1
    bearer_token_env_var: INTERNAL_MCP_TOKEN
"""

RETURN = r"""
path:
  description: Managed Codex config path.
  returned: always
  type: str
server:
  description: Effective server definition.
  returned: when state == 'present'
  type: dict
"""


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec=_codex_mcp_server.ARGUMENT_SPEC,
        supports_check_mode=True,
    )

    try:
        path = _agent_config_common.resolve_scoped_config_path(
            path=module.params.get("path"),
            scope=module.params["scope"],
            project_dir=module.params.get("project_dir"),
            user_path="~/.codex/config.toml",
            project_relative_path=str(Path(".codex") / ("config.toml")),
        )
    except ValueError as exc:
        module.fail_json(msg=str(exc))

    params = typ.cast("CodexCliMcpServerParams", module.params)
    desired: ConfigurationMapping | None = None
    if module.params["state"] == "present":
        try:
            desired = _codex_mcp_server.build_server_definition(params)
        except ValueError as exc:
            module.fail_json(msg=str(exc))

    try:
        changed, data = _agent_config_common.manage_named_toml_entry(
            module=module,
            path=path,
            root_key="mcp_servers",
            name=module.params["name"],
            # The builder produces JSON-shaped values, and TOML's extra scalar
            # types (dates and times) only reach a ``TomlMapping`` by parsing an
            # existing document.  The cast records that widening at the boundary
            # the two value families meet.
            desired=typ.cast("TomlMapping | None", desired),
            state=module.params["state"],
        )
    except TypeError as exc:
        # A malformed existing config.toml is a domain error from
        # ``_validate_toml_root``; report it the way ``fail_json`` always did.
        module.fail_json(msg=str(exc))

    result = {
        "changed": changed,
        "path": path,
        "scope": module.params["scope"],
        "name": module.params["name"],
    }
    if module.params["state"] == "present":
        # ``manage_named_toml_entry`` fails the module unless the root under
        # ``mcp_servers`` is a table, so the mapping below is the one it just
        # managed.
        servers = typ.cast("ConfigurationMapping", data.get("mcp_servers") or {})
        result["server"] = servers.get(module.params["name"], desired)

    module.exit_json(**result)


if __name__ == "__main__":
    main()
