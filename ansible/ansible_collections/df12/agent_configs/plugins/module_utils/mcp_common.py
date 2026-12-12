"""Shared validation for MCP server definitions.

Every MCP-capable module in this collection accepts the same ``transport``
contract: the transport is required, a ``stdio`` transport needs a command, and
a network transport needs a URL.  The modules differ only in which transports
they allow and in how they word the missing-URL message, so both are parameters
of the check below rather than copies of it.
"""

import collections.abc as cabc
import typing as typ


class TransportParams(typ.TypedDict):
    """The transport-bearing keys of an MCP server parameter mapping.

    A module's own parameter ``TypedDict`` carries more keys than this one, all
    of them optional, so a mapping that satisfies that contract also satisfies
    this one.  ``args``, ``env``, ``headers``, and ``extra`` hold
    provider-specific JSON the transport check never reads, so they are absent
    rather than typed here.
    """

    transport: typ.NotRequired[str | None]
    command: typ.NotRequired[str | None]
    url: typ.NotRequired[str | None]


def _require_transport(transport: str | None) -> str:
    """Return ``transport`` once it is known to be present.

    Parameters
    ----------
    transport : str | None
        Transport read from the server definition.

    Returns
    -------
    str
        The transport named by the definition.

    Raises
    ------
    ValueError
        If ``transport`` is ``None``.
    """
    if transport is None:
        msg = "transport is required when state=present"
        raise ValueError(msg)
    return transport


def _require_supported_transport(
    transport: str, supported_transports: cabc.Sequence[str]
) -> None:
    """Raise unless ``transport`` is one the calling module accepts.

    Parameters
    ----------
    transport : str
        Transport named by the server definition.
    supported_transports : collections.abc.Sequence[str]
        Transports the calling module accepts, listed in message order.

    Raises
    ------
    ValueError
        If ``transport`` is absent from ``supported_transports``.
    """
    if transport not in supported_transports:
        msg = f"transport must be one of: {', '.join(supported_transports)}"
        raise ValueError(msg)


def _require_endpoint(
    params: TransportParams, transport: str, url_required_message: str
) -> None:
    """Raise unless the endpoint ``transport`` selects carries a value.

    Parameters
    ----------
    params : TransportParams
        Module parameters describing an MCP server.
    transport : str
        Transport named by the server definition.
    url_required_message : str
        Message reported when a network transport has no URL.  Each module
        words it for its own transport set.

    Raises
    ------
    ValueError
        If ``command`` is absent for a stdio transport, or if ``url`` is absent
        for a network transport.
    """
    if transport == "stdio":
        if not params.get("command"):
            msg = "command is required when transport=stdio"
            raise ValueError(msg)
    elif not params.get("url"):
        raise ValueError(url_required_message)


def validate_transport_params(
    params: TransportParams,
    *,
    supported_transports: cabc.Sequence[str],
    url_required_message: str,
) -> None:
    """Validate the transport keys of an MCP server definition.

    Parameters
    ----------
    params : TransportParams
        Module parameters describing an MCP server.
    supported_transports : collections.abc.Sequence[str]
        Transports the calling module accepts, listed in message order.
    url_required_message : str
        Message reported when a network transport has no URL.  Each module
        words it for its own transport set.

    Notes
    -----
    The checks this function delegates to raise ``ValueError``: the transport is
    required, it must be one the module supports, and the endpoint it selects
    must carry a value (``command`` for ``stdio``, ``url`` otherwise).

    The transport check duplicates ``argument_spec``'s ``choices`` on purpose:
    the helper accepts plain mappings, so it is reachable without Ansible's
    argument parsing, and a caller that bypasses the framework must still be
    told which transports the domain allows.
    """
    transport = _require_transport(params.get("transport"))
    _require_supported_transport(transport, supported_transports)
    _require_endpoint(params, transport, url_required_message)


def make_transport_validator(
    *,
    supported_transports: cabc.Sequence[str],
    url_required_message: str,
) -> cabc.Callable[[TransportParams], None]:
    """Bind one module's transport policy to the shared pure validator.

    Parameters
    ----------
    supported_transports : collections.abc.Sequence[str]
        Transports accepted by the module, in operator-visible message order.
    url_required_message : str
        Module-specific message for a network transport without a URL.

    Returns
    -------
    collections.abc.Callable[[TransportParams], None]
        A plain-value validator that raises ``ValueError`` for invalid
        transport parameters.
    """

    def validate_server_definition_params(params: TransportParams) -> None:
        """Validate parameters against the bound transport policy."""
        validate_transport_params(
            params,
            supported_transports=supported_transports,
            url_required_message=url_required_message,
        )

    return validate_server_definition_params
