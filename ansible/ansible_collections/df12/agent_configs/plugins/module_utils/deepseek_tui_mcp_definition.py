"""Build and validate DeepSeek MCP server definitions.

This helper is restricted to the DeepSeek module; path resolution and JSON
publication stay at the Ansible boundary.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_validators as _validators,
)


@dataclasses.dataclass(frozen=True, slots=True)
class ServerParams:
    """Value object encapsulating the parameters of one DeepSeek-TUI MCP server."""

    transport: str
    command: str | None = None
    args: list[str] = dataclasses.field(default_factory=list)
    env: dict[str, typ.Any] = dataclasses.field(default_factory=dict)
    url: str | None = None
    disabled: bool | None = None
    enabled: bool | None = None
    required: bool | None = None
    connect_timeout: int | None = None
    execute_timeout: int | None = None
    read_timeout: int | None = None
    enabled_tools: list[str] | None = None
    disabled_tools: list[str] | None = None
    extra: dict[str, typ.Any] = dataclasses.field(default_factory=dict)


def build_server_definition(params: ServerParams) -> dict[str, typ.Any]:
    """Build a DeepSeek-TUI MCP server definition from domain parameters.

    Parameters
    ----------
    params : ServerParams
        Transport, optional settings, and extra fields for the server.

    Returns
    -------
    dict[str, Any]
        The cleaned DeepSeek-TUI MCP server definition.

    Raises
    ------
    ValueError
        If extra fields attempt to replace managed server fields.

    Examples
    --------
    >>> build_server_definition(ServerParams(transport="http", url="https://mcp.test"))
    {'transport': 'http', 'url': 'https://mcp.test'}
    """
    managed_keys = {
        "transport",
        "command",
        "args",
        "env",
        "url",
        "disabled",
        "enabled",
        "required",
        "connect_timeout",
        "execute_timeout",
        "read_timeout",
        "enabled_tools",
        "disabled_tools",
    }
    conflicting_keys = set(params.extra) & managed_keys
    if conflicting_keys:
        msg = (
            "extra cannot override managed MCP fields: "
            f"{', '.join(sorted(conflicting_keys))}"
        )
        raise ValueError(msg)

    desired: dict[str, object]
    if params.transport == "stdio":
        desired = {
            "transport": params.transport,
            "command": params.command,
            "args": params.args,
            "env": params.env,
        }
    else:
        desired = {"transport": params.transport, "url": params.url}

    desired.update(
        _agent_config_common.clean_dict({
            "disabled": params.disabled,
            "enabled": params.enabled,
            "required": params.required,
            "connect_timeout": params.connect_timeout,
            "execute_timeout": params.execute_timeout,
            "read_timeout": params.read_timeout,
            "enabled_tools": params.enabled_tools,
            "disabled_tools": params.disabled_tools,
        })
    )
    desired.update(params.extra)
    return _agent_config_common.clean_dict(desired)


def validate_present_server_params(params: dict[str, typ.Any]) -> None:
    """Validate MCP parameters that are required only when the server exists.

    Parameters
    ----------
    params : dict[str, Any]
        Present-state module parameters; Ansible validates transport choices.

    Raises
    ------
    ValueError
        If transport is missing, stdio lacks a command, or HTTP lacks a URL.

    Examples
    --------
    >>> validate_present_server_params({"transport": "stdio", "command": "mcp"})
    """  # ruff: ignore[docstring-extraneous-exception] - raised by require_when on this module's behalf.
    transport = params.get("transport")
    _validators.require_when(
        params, field="transport", selector="state", value="present"
    )
    if transport == "stdio":
        _validators.require_when(
            params, field="command", selector="transport", value="stdio"
        )
    else:
        _validators.require_when(
            params, field="url", selector="transport", value="http"
        )
