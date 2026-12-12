"""Turn one MCP module's declaration into its schema and its payload.

Ansible fixes every MCP parameter name and the unit suite pins the rendered
order, so each module's argument specification is part of its published
contract. Two consequences follow, and both are why these builders live beside
the declarations in :mod:`mcp_server_params` rather than beside the entry
manager in :mod:`mcp_server_definition`:

* the full schema must exist before an ``AnsibleModule`` instance does, so the
  transport tables cannot be read off a module; and
* a module that restated the order could drift from its peers, so the shared
  entries are assembled once, here.

A CLI therefore declares only ``remote_choices``, its own overrides and its
full parameter order, and both its schema and its payload follow. The entry
manager imports from this module, never the other way around.
"""

from __future__ import annotations

import typing as typ

from .config_mapping import clean_dict
from .mcp_server_params import (
    _MCP_ARGUMENTS,
    McpServerSpec,
    ServerParams,
    TransportFields,
    build_field_payload,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def build_mcp_server_definition(params: ServerParams) -> dict[str, typ.Any]:
    """Layer one MCP server definition from its parameter groups.

    The layering is a contract rather than an implementation detail: the
    transport fields come first, a CLI's common settings outrank them, and the
    operator's ``extra`` mapping outranks both. ``None``-valued keys are
    dropped at the end, so a caller may declare a mapping parameter Ansible
    handed back as ``None`` without special-casing it.

    Parameters
    ----------
    params : ServerParams
        The transport selection, its fields, the CLI's common settings, and
        the operator's additions.

    Returns
    -------
    dict[str, Any]
        The cleaned MCP server definition.

    Examples
    --------
    >>> build_mcp_server_definition(ServerParams(
    ...     transport="http",
    ...     transport_fields={"url": "https://mcp.test"},
    ... ))
    {'url': 'https://mcp.test'}
    >>> build_mcp_server_definition(ServerParams(
    ...     transport="stdio",
    ...     transport_fields={"command": "serve", "args": None},
    ...     common={"enabled": True},
    ...     extra={"args": ["--stdio"]},
    ... ))
    {'command': 'serve', 'args': ['--stdio'], 'enabled': True}

    The later layers replace a value in place rather than moving the key, so
    ``args`` keeps the position it had in the transport fields even though
    ``extra`` supplied its final value.
    """
    desired: dict[str, typ.Any] = dict(params.transport_fields)
    desired.update(clean_dict(params.common))
    desired.update(params.extra)
    return clean_dict(desired)


def build_mcp_server_payload(
    params: cabc.Mapping[str, typ.Any],
    *,
    stdio_fields: TransportFields,
    remote_fields: TransportFields,
    common_fields: cabc.Mapping[str, str] | None = None,
) -> dict[str, typ.Any]:
    """Build one provider's MCP payload from its field declarations.

    Parameters
    ----------
    params : Mapping[str, Any]
        Plain module parameters. The caller validates transport requirements
        before invoking this payload builder.
    stdio_fields : TransportFields
        Payload fields used by a ``stdio`` transport.
    remote_fields : TransportFields
        Payload fields used by a network transport.
    common_fields : Mapping[str, str] or None
        Document keys and parameter names shared by both transport types.

    Returns
    -------
    dict[str, Any]
        The effective provider payload after common settings and ``extra``
        override transport-specific fields.
    """
    transport = params.get("transport")
    selected_fields = stdio_fields if transport == "stdio" else remote_fields
    return build_mcp_server_definition(
        ServerParams(
            transport=transport,
            transport_fields=selected_fields.build(params, transport),
            common=build_field_payload(params, common_fields or {}),
            extra=params.get("extra") or {},
        )
    )


def _remote_transport_label(remote_choices: cabc.Sequence[str]) -> str:
    """Name the non-stdio transports in a URL-required failure message.

    Returns
    -------
    str
        The remote transport names joined with ``or``; ``sse`` and ``http``
        read as ``http or sse``.
    """
    return " or ".join(str(choice) for choice in remote_choices if choice != "stdio")


def validate_present_server_params(
    params: cabc.Mapping[str, typ.Any],
    *,
    remote_choices: cabc.Sequence[str],
) -> None:
    """Validate the parameters an MCP module requires when the server exists.

    Ansible enforces the transport choices, so this checks only what it cannot:
    that a transport was selected at all, that a ``stdio`` server names a
    command, and that a remote server names a URL. The validation order is
    part of each module's contract -- a missing transport is reported before
    the transport-specific check, and a ``stdio`` server without a command
    fails without consulting the remote fields.

    Parameters
    ----------
    params : Mapping[str, Any]
        The module parameters supplying ``transport``, ``command`` and ``url``.
    remote_choices : Sequence[str]
        The transports that carry a URL; only the names other than ``stdio``
        are used, and only to word the failure message.

    Raises
    ------
    ValueError
        If transport is missing, stdio lacks a command, or a remote transport
        lacks a URL.

    Examples
    --------
    >>> validate_present_server_params(
    ...     {"transport": "stdio", "command": "mcp"}, remote_choices=("http",)
    ... )
    """
    transport = params.get("transport")
    if transport is None:
        msg = "transport is required when state=present"
        raise ValueError(msg)
    if transport == "stdio":
        _require_stdio_command(params)
        return
    _require_remote_url(params, remote_choices)


def _require_stdio_command(params: cabc.Mapping[str, typ.Any]) -> None:
    """Require a command for a stdio transport.

    Raises
    ------
    ValueError
        If the ``stdio`` server names no command.
    """
    if not params.get("command"):
        msg = "command is required when transport=stdio"
        raise ValueError(msg)


def _require_remote_url(
    params: cabc.Mapping[str, typ.Any], remote_choices: cabc.Sequence[str]
) -> None:
    """Require a URL for a remote transport.

    Raises
    ------
    ValueError
        If the remote server names no URL, naming the accepted transports.
    """
    if not params.get("url"):
        label = _remote_transport_label(remote_choices)
        msg = f"url is required when transport is {label}"
        raise ValueError(msg)


def build_mcp_argument_spec(spec: McpServerSpec) -> dict[str, typ.Any]:
    """Build the argument spec for one MCP module from its declaration.

    Ansible fixes every parameter name, and the unit suite pins the rendered
    order, so the schema is part of each module's contract. Assembling it here
    means a module declares only its transport choices and its own extra
    arguments, and the shared entries cannot drift from their peers.

    Parameters
    ----------
    spec : McpServerSpec
        The CLI's declaration: ``remote_choices`` supplies the transport
        choices, ``argument_order`` the full parameter order, and
        ``argument_overrides`` the entries this CLI declares itself.

    Returns
    -------
    dict[str, Any]
        The complete Ansible argument specification, in declaration order.
    """
    unknown = [
        name
        for name in spec.argument_order
        if name not in _MCP_ARGUMENTS and name not in spec.argument_overrides
    ]
    # ruff: ignore[assert] - a module-authoring error must stop import.
    assert not unknown, f"mcp argument order names undeclared parameters: {unknown}"
    argument_spec: dict[str, typ.Any] = {}
    for name in spec.argument_order:
        if name in spec.argument_overrides:
            argument_spec[name] = dict(spec.argument_overrides[name])
            continue
        entry = dict(_MCP_ARGUMENTS[name])
        if name == "transport":
            entry["choices"] = list(spec.remote_choices)
        argument_spec[name] = entry
    return argument_spec
