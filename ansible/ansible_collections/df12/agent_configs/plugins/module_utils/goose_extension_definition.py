"""Validate and build native goose extension definitions.

Transport-specific validation is scoped to goose; the module retains configuration
path resolution, publication, and logging.
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_validators as _validators,
)

if typ.TYPE_CHECKING:
    from .goose_extension_types import (
        BuiltinExtensionDefinition,
        DynamicExtensionDefinition,
        ExtensionDefinition,
        ExtensionParams,
        StdioExtensionDefinition,
        StreamableHttpExtensionDefinition,
    )

MANAGED_KEYS = frozenset({
    "type",
    "name",
    "cmd",
    "args",
    "envs",
    "env_keys",
    "uri",
    "headers",
    "enabled",
    "bundled",
    "description",
    "timeout",
    "available_tools",
})


def _build_stdio_extension_definition(
    params: ExtensionParams,
) -> StdioExtensionDefinition:
    """Build the transport-specific fields for a stdio extension.

    Returns
    -------
    StdioExtensionDefinition
        The stdio extension fields, including its command and arguments.
    """
    return {
        "type": "stdio",
        "name": params.name,
        "cmd": params.cmd,
        "args": params.args,
        "envs": params.envs,
    }


def _build_streamable_http_extension_definition(
    params: ExtensionParams,
) -> StreamableHttpExtensionDefinition:
    """Build the transport-specific fields for a Streamable HTTP extension.

    Returns
    -------
    StreamableHttpExtensionDefinition
        The Streamable HTTP extension fields, including its URI and headers.
    """
    desired: StreamableHttpExtensionDefinition = {
        "type": "streamable_http",
        "name": params.name,
        "uri": params.uri,
    }
    if params.envs:
        desired["envs"] = params.envs
    if params.headers:
        desired["headers"] = params.headers
    return desired


def _build_builtin_extension_definition(
    params: ExtensionParams,
) -> BuiltinExtensionDefinition:
    """Build the transport-specific fields for a builtin extension.

    Returns
    -------
    BuiltinExtensionDefinition
        The builtin extension fields for the selected extension name.
    """
    return {"type": "builtin", "name": params.name}


def build_extension_definition(params: ExtensionParams) -> ExtensionDefinition:
    """Build a goose extension definition from domain parameters.

    Parameters
    ----------
    params : ExtensionParams
        Validated transport settings and optional extension fields.

    Returns
    -------
    ExtensionDefinition
        The cleaned extension definition for the selected transport.

    Raises
    ------
    ValueError
        If extra fields attempt to replace managed extension fields.

    Examples
    --------
    >>> from .goose_extension_types import ExtensionParams
    >>> build_extension_definition(ExtensionParams(type="builtin", name="developer"))
    {'type': 'builtin', 'name': 'developer'}
    """
    conflicting_keys = set(params.extra) & MANAGED_KEYS
    if conflicting_keys:
        msg = (
            "extra cannot override managed extension fields: "
            f"{', '.join(sorted(conflicting_keys))}"
        )
        raise ValueError(msg)

    extension_builders = {
        "stdio": _build_stdio_extension_definition,
        "streamable_http": _build_streamable_http_extension_definition,
        "builtin": _build_builtin_extension_definition,
    }
    desired = typ.cast(
        "DynamicExtensionDefinition", extension_builders[params.type](params)
    )

    desired.update(
        _agent_config_common.clean_dict({
            "env_keys": params.env_keys,
            "enabled": params.enabled,
            "bundled": params.bundled,
            "description": params.description,
            "timeout": params.timeout,
            "available_tools": params.available_tools,
        })
    )
    desired.update(params.extra)
    return typ.cast("ExtensionDefinition", _agent_config_common.clean_dict(desired))


def _validate_streamable_http_params(params: dict[str, typ.Any]) -> None:
    """Raise ValueError when Streamable HTTP lacks its required URI.

    Raises
    ------
    ValueError
        If the Streamable HTTP URI is missing or blank.
    """
    if not isinstance(uri := params.get("uri"), str) or not uri.strip():
        msg = (
            "uri is required when type=streamable_http "
            f"name={params.get('name')!r} scope={params.get('scope')!r}"
        )
        raise ValueError(msg)


def _headers_have_only_string_entries(headers: dict[object, object]) -> bool:
    """Return True if every header key and value is a string.

    Returns
    -------
    bool
        Whether every header name and value is a string.
    """
    return all(
        isinstance(key, str) and isinstance(header_value, str)
        for key, header_value in headers.items()
    )


def validate_headers_argument(value: object) -> dict[str, str]:
    """Validate and return an HTTP header mapping without coercing entries.

    Parameters
    ----------
    value : object
        Candidate header mapping supplied through the Ansible argument parser.

    Returns
    -------
    dict[str, str]
        The original string-to-string mapping, retaining its identity.

    Raises
    ------
    TypeError
        If headers is not a string-to-string mapping.

    Examples
    --------
    >>> validate_headers_argument({"Authorization": "Bearer token"})
    {'Authorization': 'Bearer token'}
    """
    if not isinstance(value, dict):
        msg = "headers must be a dictionary"
        raise TypeError(msg)

    headers = typ.cast("dict[object, object]", value)
    if not _headers_have_only_string_entries(headers):
        msg = "headers keys and values must be strings"
        raise TypeError(msg)

    return typ.cast("dict[str, str]", headers)


def validate_present_extension_params(params: dict[str, typ.Any]) -> None:
    """Validate extension parameters that are required only when present.

    Parameters
    ----------
    params : dict[str, Any]
        Present-state parameters with extension type choices checked by Ansible.

    Raises
    ------
    ValueError
        If type is missing, stdio lacks a command, or Streamable HTTP lacks
        a non-blank URI.

    Examples
    --------
    >>> validate_present_extension_params({"type": "builtin"})
    """
    extension_type = params.get("type")
    if extension_type is None:
        msg = (
            "type is required when state=present "
            f"name={params.get('name')!r} scope={params.get('scope')!r}"
        )
        raise ValueError(msg)
    match extension_type:
        case "stdio":
            _validators.require_when(
                params, field="cmd", selector="type", value="stdio"
            )
        case "streamable_http":
            _validate_streamable_http_params(params)
        case _:
            # ``builtin`` is the only remaining choice and needs no extra
            # parameters, so acceptance here is deliberate rather than an
            # unhandled case.
            pass
