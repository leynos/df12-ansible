"""Codex CLI MCP schema and pure server-definition helpers.

This module owns Codex-specific MCP declarations and binds the shared transport
validator to Codex's supported transports and established error wording. The
schema and payload algorithms remain in the shared MCP utilities.
"""

from __future__ import annotations

import typing as typ

from .mcp_common import make_transport_validator
from .mcp_server_params import McpServerSpec, TransportFields
from .mcp_server_schema import build_mcp_argument_spec, build_mcp_server_payload

if typ.TYPE_CHECKING:
    from .agent_config_common import ConfigurationMapping
    from .codex_types import CodexCliMcpServerParams

MCP = McpServerSpec(
    remote_choices=("stdio", "http"),
    stdio_fields=TransportFields(
        fields={
            "command": "command",
            "args": "args",
            "env": "env",
            "env_vars": "env_vars",
            "cwd": "cwd",
        },
        defaults={"env": {}},
    ),
    remote_fields=TransportFields(
        fields={
            "url": "url",
            "bearer_token_env_var": "bearer_token_env_var",
            "http_headers": "http_headers",
            "env_http_headers": "env_http_headers",
        },
        defaults={"http_headers": {}, "env_http_headers": {}},
    ),
    common_fields={
        "startup_timeout_sec": "startup_timeout_sec",
        "tool_timeout_sec": "tool_timeout_sec",
        "enabled": "enabled",
        "required": "required",
        "enabled_tools": "enabled_tools",
        "disabled_tools": "disabled_tools",
    },
    argument_overrides={
        "args": {"type": "list", "elements": "str"},
        "env_vars": {"type": "list", "elements": "str"},
        "cwd": {"type": "path"},
        # This is a variable name written to the config, not a secret value.
        "bearer_token_env_var": {"type": "str", "no_log": False},
        "http_headers": {"type": "dict", "default": {}},
        "env_http_headers": {"type": "dict", "default": {}},
        "startup_timeout_sec": {"type": "int"},
        "tool_timeout_sec": {"type": "int"},
        "enabled": {"type": "bool"},
        "required": {"type": "bool"},
        "enabled_tools": {"type": "list", "elements": "str"},
        "disabled_tools": {"type": "list", "elements": "str"},
    },
    argument_order=(
        "name",
        "state",
        "scope",
        "project_dir",
        "path",
        "transport",
        "command",
        "args",
        "env",
        "env_vars",
        "cwd",
        "url",
        "bearer_token_env_var",
        "http_headers",
        "env_http_headers",
        "startup_timeout_sec",
        "tool_timeout_sec",
        "enabled",
        "required",
        "enabled_tools",
        "disabled_tools",
        "extra",
    ),
    root_key="mcp_servers",
    user_path="~/.codex/config.toml",
    project_relative_path=".codex/config.toml",
)
ARGUMENT_SPEC = build_mcp_argument_spec(MCP)

_SUPPORTED_TRANSPORTS = ("stdio", "http")


validate_server_definition_params = make_transport_validator(
    supported_transports=_SUPPORTED_TRANSPORTS,
    url_required_message="url is required when transport=http",
)


def build_server_definition(params: CodexCliMcpServerParams) -> ConfigurationMapping:
    """Build the Codex CLI MCP server definition from plain parameters.

    Parameters
    ----------
    params : CodexCliMcpServerParams
        Module parameters describing an MCP server.

    Returns
    -------
    ConfigurationMapping
        Effective server definition with ``None`` values removed.
    """
    validate_server_definition_params(params)
    return build_mcp_server_payload(
        params,
        stdio_fields=MCP.stdio_fields,
        remote_fields=MCP.remote_fields,
        common_fields=MCP.common_fields,
    )
