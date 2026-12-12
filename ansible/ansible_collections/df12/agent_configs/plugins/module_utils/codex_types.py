"""Typed parameter contracts for Codex CLI hook and MCP modules.

These shapes cover the plain values accepted by their respective validators.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils import (
        agent_config_common as _agent_config_common,
    )


class CodexCliHookParams(typ.TypedDict):
    """Codex CLI hook parameters read by this module's pure helpers.

    ``command`` is required by ``argument_spec`` and is the hook's identity, so
    it is required here too.  The rest are optional: each helper reads the
    subset it needs, and ``_resolve_hook_paths`` is reachable with a partial
    mapping.  ``extra`` stays an open mapping because operators choose the keys
    a hook definition carries.
    """

    command: str
    scope: typ.NotRequired[str]
    path: typ.NotRequired[str | None]
    config_path: typ.NotRequired[str | None]
    project_dir: typ.NotRequired[str | None]
    timeout: typ.NotRequired[int | None]
    async_hook: typ.NotRequired[bool]
    status_message: typ.NotRequired[str | None]
    extra: typ.NotRequired[_agent_config_common.ConfigurationMapping | None]


class CodexCliMcpServerParams(typ.TypedDict):
    """MCP server parameters read by this module's pure helpers.

    Every key is optional because the helpers are reachable with a partial
    mapping: ``validate_server_definition_params`` decides at runtime which
    keys a given transport requires.  ``env``, ``http_headers``,
    ``env_http_headers``, and ``extra`` stay open mappings, and the tool lists
    are JSON value lists, because a Codex MCP server definition carries
    provider-specific JSON whose shape the module does not own.
    """

    transport: typ.NotRequired[str | None]
    command: typ.NotRequired[str | None]
    args: typ.NotRequired[list[_agent_config_common.ConfigurationValue] | None]
    env: typ.NotRequired[_agent_config_common.ConfigurationMapping | None]
    env_vars: typ.NotRequired[list[_agent_config_common.ConfigurationValue] | None]
    cwd: typ.NotRequired[str | None]
    url: typ.NotRequired[str | None]
    bearer_token_env_var: typ.NotRequired[str | None]
    http_headers: typ.NotRequired[_agent_config_common.ConfigurationMapping | None]
    env_http_headers: typ.NotRequired[_agent_config_common.ConfigurationMapping | None]
    startup_timeout_sec: typ.NotRequired[int | None]
    tool_timeout_sec: typ.NotRequired[int | None]
    enabled: typ.NotRequired[bool | None]
    required: typ.NotRequired[bool | None]
    enabled_tools: typ.NotRequired[list[_agent_config_common.ConfigurationValue] | None]
    disabled_tools: typ.NotRequired[
        list[_agent_config_common.ConfigurationValue] | None
    ]
    extra: typ.NotRequired[_agent_config_common.ConfigurationMapping | None]
