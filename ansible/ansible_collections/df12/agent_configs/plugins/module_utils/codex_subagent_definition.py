"""Build validated Codex subagent and MCP definitions.

These helpers are scoped to Codex document construction; file transactions remain
in codex_ops. Existing helper exports remain available there.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    subagents as _subagent_common,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_OPTIONAL_BLANK_CHECKED_FIELDS: tuple[str, ...] = (
    "model",
    "model_reasoning_effort",
    "sandbox_mode",
)


_KNOWN_MCP_SERVER_CONFIGS: dict[str, dict[str, object]] = {
    "context_pack": {
        "command": "mcp-context-pack",
        "env": {
            # Codex spawns MCP servers without a shell and mcp-context-pack
            # never expands "~", so a literal tilde here would materialise a
            # "./~" directory inside the agent's session cwd. The leading
            # tilde is expanded to the target user's home when the concrete
            # config is built in _mcp_server_config.
            "CONTEXT_PACK_ROOT": "~/.local/state/context-pack",
            "CONTEXT_PACK_SOURCE_ROOT": "__SESSION_CWD__",
            "CONTEXT_PACK_LOG": "mcp_context_pack=info",
            "CONTEXT_PACK_INITIALIZE_TIMEOUT_MS": "20000",
            "CONTEXT_PACK_MAX_PACK_BYTES": "524288",
            "CONTEXT_PACK_MAX_SOURCE_BYTES": "2097152",
            "CONTEXT_PACK_EXPIRED_GRACE_SECONDS": "900",
        },
    },
}


class UnsupportedMcpServerError(ValueError):
    """Raised when a subagent selects an unregistered MCP server name."""


def _expand_env_value(value: object) -> object:
    """Expand a leading ``~`` in one env value; pass other values through.

    Returns
    -------
    object
        The value with a leading home marker expanded when it is a path-like
        string.
    """
    match value:
        case str() as text if text.startswith("~"):
            return str(Path(text).expanduser())
        case _:
            return value


def _expand_env_home_paths(env: dict[str, object]) -> dict[str, object]:
    """Expand a leading ``~`` in env values to the target user's home.

    Returns
    -------
    dict[str, object]
        A copy of the environment mapping with leading home markers expanded
        in string values.
    """
    return {key: _expand_env_value(value) for key, value in env.items()}


def _mcp_server_config(server_name: str) -> dict[str, object]:
    """Return a concrete Codex MCP definition for a selected server name.

    Returns
    -------
    dict[str, object]
        The selected server definition with its Codex-specific command and
        arguments.

    Raises
    ------
    UnsupportedMcpServerError
        If the requested server name has no supported concrete
        configuration.
    """
    server_config = _KNOWN_MCP_SERVER_CONFIGS.get(server_name)
    if server_config is None:
        supported = ", ".join(sorted(_KNOWN_MCP_SERVER_CONFIGS))
        message = (
            "Unsupported Codex subagent MCP server "
            f"{server_name!r}; supported names: {supported}"
        )
        raise UnsupportedMcpServerError(message)
    concrete: dict[str, object] = {}
    for key, value in server_config.items():
        match value:
            case dict() if key == "env":
                concrete[key] = _expand_env_home_paths(value)
            case dict():
                concrete[key] = dict(value)
            case _:
                concrete[key] = value
    return concrete


def build_mcp_server_config(
    mcp_servers: list[str] | None,
) -> dict[str, dict[str, object]] | None:
    """Return Codex's map-shaped MCP server config for selected servers.

    Custom agent files flatten into Codex's ordinary ``ConfigToml`` shape,
    so selected MCP servers must render as real server definitions rather
    than references to the parent ``config.toml``.

    Parameters
    ----------
    mcp_servers:
        Selected MCP server names, or ``None`` when the selection is unset.
        Names must be explicitly registered by this module.

    Returns
    -------
    dict[str, dict[str, object]] | None
        A mapping keyed by server name, an empty mapping for an explicit empty
        selection, or ``None`` when the selection is unset.
    """
    if mcp_servers is None:
        return None
    return {server_name: _mcp_server_config(server_name) for server_name in mcp_servers}


def validate_subagent_definition_params(params: cabc.Mapping[str, object]) -> list[str]:
    """Return validation errors for a present-state subagent definition.

    The validator is framework-independent so callers can test domain
    rules without constructing an ``AnsibleModule``. Required fields are
    reported one at a time so the operator sees a deterministic first
    failure cause; blank-string errors are aggregated through the shared
    :func:`subagents.validate_optional_string_fields` helper.

    Returns
    -------
    list[str]
        Validation messages for the present-state definition; an empty list
        indicates valid input.
    """
    if not params.get("description"):
        return ["description is required when state=present"]
    if not params.get("developer_instructions"):
        return ["developer_instructions is required when state=present"]
    blank_errors = _subagent_common.validate_optional_string_fields(
        params, _OPTIONAL_BLANK_CHECKED_FIELDS
    )
    if blank_errors:
        return blank_errors[:1]
    return []


def build_subagent_definition(params: cabc.Mapping[str, object]) -> dict:
    """Build the subagent TOML document from already-validated parameters.

    ``extra`` keys are merged after the managed keys so an operator
    cannot silently replace an existing managed value via the extras
    map. The final dictionary is passed through ``clean_dict`` to drop
    keys whose value is ``None`` so the rendered TOML stays compact.

    Returns
    -------
    dict
        The managed subagent document with validated optional values and
        permitted extra fields.
    """
    # The module boundary validates extra as a mapping and MCP names as strings.
    extra = typ.cast("cabc.Mapping[str, object]", params.get("extra") or {})
    selected_servers = typ.cast("list[str] | None", params.get("mcp_servers"))
    desired = {
        "name": params["name"],
        "description": params.get("description"),
        "developer_instructions": params.get("developer_instructions"),
        "nickname_candidates": params.get("nickname_candidates"),
        "model": params.get("model"),
        "model_reasoning_effort": params.get("model_reasoning_effort"),
        "sandbox_mode": params.get("sandbox_mode"),
        "mcp_servers": build_mcp_server_config(selected_servers),
    }
    desired.update({key: value for key, value in extra.items() if key not in desired})
    return _agent_config_common.clean_dict(desired)
