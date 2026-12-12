"""Declare what distinguishes one MCP module's server payload from another.

The collection's MCP modules differ in four ways, and all four are data: the
transports they allow, whether a remote transport stores its name, which
module parameters the selected transport writes under which document key, and
which parameters apply to every transport. Written as a literal ``if``/``else``
per module, the same five-line payload dictionary appeared four times and the
same argument specification six times, so a new parameter had to be added in
both places and the two could disagree.

The specification lives here rather than beside the builder because the
argument specification is assembled from it: Ansible needs the full schema
before the module instance exists, so the transport tables cannot be read off
a module. A CLI therefore declares its tables once and both its schema and its
payload follow from that declaration.
"""

from __future__ import annotations

import copy
import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@dataclasses.dataclass(frozen=True, slots=True)
class TransportFields:
    """One transport's payload keys and the parameters that supply them.

    Every ``fields`` entry names both a document key and the module parameter
    that fills it, because where the two agree there is no way to tell which
    one a lone name meant. ``transport_key`` names the key this table fills
    with the selected transport instead of a parameter: Factory Droid stamps
    ``type`` on both of its tables, Claude Code and Cursor CLI stamp it on the
    remote table alone, and Codex CLI stamps nothing because its documents
    carry the transport in the entry's key. That key leads the payload, which
    is where the per-module dictionaries put it.

    Attributes
    ----------
    fields : Mapping[str, str]
        Document key to module parameter name, in the order the keys should
        render. The value is the ``None``-able ``params.get`` convention: an
        Ansible-declared default has already been applied, and a key that is
        still ``None`` is dropped when the definition is cleaned.
    defaults : Mapping[str, Any]
        Provider defaults keyed by module parameter name. These preserve
        builder behaviour when a plain mapping omits values that Ansible would
        otherwise supply as empty lists or mappings.
    transport_key : str or None
        Document key storing the selected transport's own name.
    """

    fields: cabc.Mapping[str, str]
    transport_key: str | None = None
    defaults: cabc.Mapping[str, typ.Any] = dataclasses.field(default_factory=dict)

    def build(
        self, params: cabc.Mapping[str, typ.Any], transport: str | None
    ) -> dict[str, typ.Any]:
        """Build this transport's payload keys from the module parameters.

        Returns
        -------
        dict[str, Any]
            The document keys the selected transport stores.
        """
        payload: dict[str, typ.Any] = {}
        if self.transport_key is not None:
            payload[self.transport_key] = transport
        for key, parameter in self.fields.items():
            value = params.get(parameter)
            payload[key] = (
                copy.deepcopy(self.defaults[parameter])
                if value is None and parameter in self.defaults
                else value
            )
        return payload


@dataclasses.dataclass(frozen=True, slots=True)
class McpServerSpec:
    """Everything one MCP module declares about itself.

    The six MCP modules are one module with different constants, and these are
    the constants. Grouping them means a CLI states its own facts once, in the
    module that owns them, and the shared schema and payload builders read
    them from one place. The document key, the two file paths and the
    transport names are all plain strings, so bundling them also keeps a call
    site from transposing one for another.

    Attributes
    ----------
    remote_choices : Sequence[str]
        Every transport Ansible accepts, including ``stdio``. The names other
        than ``stdio`` are the ones that require a URL, and they are also the
        ones a failure message names.
    stdio_fields : TransportFields
        The keys a ``stdio`` server stores.
    remote_fields : TransportFields
        The keys a remote server stores.
    common_fields : Mapping[str, str]
        Document key to module parameter name for settings applied to every
        transport, in render order.
    argument_overrides : Mapping[str, Any]
        Argument-spec entries this CLI declares itself: new parameters such as
        Codex CLI's ``env_vars`` or Cursor CLI's ``headers_helper``, and the
        shared ones it declares differently. Codex CLI is the only module
        whose ``args`` carries no default, so it overrides that entry too. The
        exceptions are why this is a mapping rather than a list of additions.
    argument_order : Sequence[str]
        Every parameter the module declares, in order, whether it comes from
        the shared schema or from ``argument_overrides``. Real, and
        load-bearing: the rendered specification is part of the module's
        published contract.
    root_key : str
        The document key holding this CLI's server collection.
    user_path : str
        The user-scoped configuration file.
    project_relative_path : str
        The project-scoped configuration file, relative to the project root.
    """

    remote_choices: cabc.Sequence[str]
    stdio_fields: TransportFields
    remote_fields: TransportFields
    common_fields: cabc.Mapping[str, str]
    argument_overrides: cabc.Mapping[str, typ.Any]
    argument_order: cabc.Sequence[str]
    root_key: str
    user_path: str
    project_relative_path: str


# The schema every MCP module declares, with the defaults it supplies. It is
# one value rather than a per-module literal because Ansible fixes the
# parameter names and the unit suite pins the rendered order, so the order is
# part of the contract and a module that restated it could drift from its
# peers. Only ``transport``'s choices vary, and each CLI sets those itself.
_MCP_ARGUMENTS: dict[str, typ.Any] = {
    "name": {"type": "str", "required": True},
    "state": {
        "type": "str",
        "choices": ["present", "absent"],
        "default": "present",
    },
    "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
    "project_dir": {"type": "path"},
    "path": {"type": "path"},
    "transport": {"type": "str"},
    "command": {"type": "str"},
    "args": {"type": "list", "elements": "str", "default": []},
    "env": {"type": "dict", "default": {}},
    "url": {"type": "str"},
    "headers": {"type": "dict", "default": {}},
    "extra": {"type": "dict", "default": {}},
}


@dataclasses.dataclass(frozen=True, slots=True)
class ServerParams:
    """One MCP module's transport selection and payload fields.

    The fields are the union of what the collection's MCP modules accept, and
    ``transport_fields`` carries the keys that belong to the selected
    transport alone. Keeping the shared settings beside the transport fields
    means a CLI's ``common`` mapping is built from one value rather than by
    reaching back into ``module.params`` from inside the builder.

    Attributes
    ----------
    transport : str or None
        The selected transport, or ``None`` when the caller named none.
    transport_fields : Mapping[str, Any]
        The keys the selected transport stores, already assembled by the
        caller.
    common : Mapping[str, Any]
        Settings applied to every transport, such as Codex CLI's timeouts or
        Factory Droid's ``disabled``. These outrank the transport fields.
    extra : Mapping[str, Any]
        The operator's raw additions, which outrank everything else.
    """

    transport: str | None
    transport_fields: cabc.Mapping[str, typ.Any]
    common: cabc.Mapping[str, typ.Any] = dataclasses.field(default_factory=dict)
    extra: cabc.Mapping[str, typ.Any] = dataclasses.field(default_factory=dict)


def build_field_payload(
    params: cabc.Mapping[str, typ.Any],
    fields: cabc.Mapping[str, str],
) -> dict[str, typ.Any]:
    """Build a payload mapping from a declared parameter table.

    Parameters
    ----------
    params : Mapping[str, Any]
        The module parameters supplying each value.
    fields : Mapping[str, str]
        Document key to module parameter name, in render order. See
        :attr:`TransportFields.fields` for the convention.

    Returns
    -------
    dict[str, Any]
        The document keys the table declares.
    """
    return TransportFields(fields=fields).build(params, None)
