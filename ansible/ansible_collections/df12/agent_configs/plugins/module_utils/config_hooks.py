"""Provide collection-owned hooks configuration helpers.

The group-mutation engine lives in :mod:`config_hook_groups`; its names are
re-exported here so ``agent_config_common``, which exposes the collection's
established utility imports as one facade, keeps offering them under the
module it has always offered them from.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule

    from .config_paths import ScopedConfigLocations
    from .config_types import ConfigurationMapping

# Re-exported for the facade rather than used here; the noqa records why the
# import is not dead code under the strict dead-code gate.
from .config_hook_groups import (
    _change_hook_groups as _change_hook_groups,
)
from .config_hook_groups import (
    _ensure_hook_group as _ensure_hook_group,
)
from .config_hook_groups import (
    _find_hook_group_index as _find_hook_group_index,
)
from .config_hook_groups import (
    _find_hook_index as _find_hook_index,
)
from .config_hook_groups import (
    _get_hook_list as _get_hook_list,
)
from .config_hook_groups import (
    _hook_group_matches as _hook_group_matches,
)
from .config_hook_groups import (
    _hook_identity_matches as _hook_identity_matches,
)
from .config_hook_groups import (
    _load_hook_document as _load_hook_document,
)
from .config_hook_groups import (
    _prune_empty_hook_roots as _prune_empty_hook_roots,
)
from .config_hook_groups import (
    _remove_hook_json_group as _remove_hook_json_group,
)
from .config_hook_groups import (
    _upsert_hook_json_group as _upsert_hook_json_group,
)
from .config_hook_groups import (
    manage_hook_json as manage_hook_json,
)
from .config_mapping import clean_dict


def build_hook_definition(
    module: AnsibleModule,
    fields: cabc.Mapping[str, str],
    *,
    type_value: str = "command",
) -> dict[str, typ.Any]:
    """Build a command hook definition from a declared field table.

    Every hook CLI writes the same three things and in the same order: a
    literal ``type``, the fields it declares, and the operator's ``extra``
    additions overriding both. The CLIs differ only in which parameters they
    declare, so each passes its own table and the sequence lives once here.
    ``None``-valued keys are dropped, so a parameter Ansible handed back as
    ``None`` needs no special case.

    Parameters
    ----------
    module : AnsibleModule
        The module instance; ``params`` supplies each declared field and the
        operator's ``extra`` mapping.
    fields : Mapping[str, str]
        Document key to module parameter name, in render order inside the
        payload. The ``type`` key is written first regardless of its position
        here, matching the literal dictionaries this replaces.
    type_value : str
        Value of the leading ``type`` key. Every current CLI writes
        ``command``; it is a parameter so a future hook kind states its own.

    Returns
    -------
    dict[str, Any]
        The cleaned hook definition.
    """
    params = module.params
    desired: dict[str, typ.Any] = {"type": type_value}
    for key, parameter in fields.items():
        desired[key] = params.get(parameter)
    desired.update(params.get("extra") or {})
    return clean_dict(desired)


def manage_hook_entry(
    module: AnsibleModule,
    *,
    path: str,
    desired: ConfigurationMapping,
) -> tuple[bool, cabc.Mapping[str, typ.Any]]:
    """Apply one command hook to a hooks document through the shared manager.

    Every command-hook CLI addresses its hook by the same four parameters and
    identifies it by the same pair of fields, so only the resolved file and
    the definition travel as arguments.

    Parameters
    ----------
    module : AnsibleModule
        The module instance; ``params`` supplies ``event``, ``matcher`` and
        ``state``.
    path : str
        The resolved hooks file to manage.
    desired : ConfigurationMapping
        The hook definition. ``state=present`` writes it; ``state=absent``
        uses its ``type`` and ``command`` to identify the hook to remove, so
        it is required in both states rather than only for ``present``.

    Returns
    -------
    tuple[bool, Mapping[str, Any]]
        Whether the document changed and the document as stored.
    """
    params = module.params
    return manage_hook_json(
        module=module,
        path=path,
        event=params["event"],
        matcher=params.get("matcher"),
        desired_hook=desired,
        state=params["state"],
        identity_keys=("type", "command"),
    )


@dataclasses.dataclass(frozen=True, slots=True)
class HookEntry:
    """One command-hook CLI's outcome, ready to be reported back.

    The three values travel together into the result payload and answer the
    same question -- what did this run do to the hooks document -- so they
    are bundled rather than passed as three positional arguments of which two
    are a ``str`` and a mapping. Naming them keeps a caller from passing the
    stored document where the requested definition was meant.

    Attributes
    ----------
    changed : bool
        Whether the hooks document changed.
    path : str
        The resolved hooks file.
    data : Mapping[str, Any]
        The document as stored, whose ``hooks`` collection is reported back.
    desired : Mapping[str, Any] or None
        The requested hook definition. It is reported only for
        ``state=present`` by default. Some existing module result contracts
        include ``hook: None`` for absent runs, which is selected explicitly
        by ``reports_absent_hook``.
    reports_absent_hook : bool
        Whether the result includes ``hook`` with a ``None`` value while the
        resource is absent.
    extra : Mapping[str, Any]
        Additional result keys a CLI reports, such as Codex CLI's
        ``config_path`` and ``feature_flag_set``.
    """

    changed: bool
    path: str
    data: cabc.Mapping[str, typ.Any]
    desired: cabc.Mapping[str, typ.Any] | None
    reports_absent_hook: bool = False
    extra: cabc.Mapping[str, typ.Any] = dataclasses.field(default_factory=dict)


def build_hook_result(module: AnsibleModule, entry: HookEntry) -> dict[str, typ.Any]:
    """Assemble the result payload every command-hook CLI reports.

    The addressing context -- scope, event, matcher, command, and the
    validated executable -- is read from the module's own parameters, because
    all three CLIs declare those under the same names. Only the outcome and
    any CLI-specific keys travel as arguments.

    Parameters
    ----------
    module : AnsibleModule
        The module instance supplying the addressing context.
    entry : HookEntry
        The run's outcome and any CLI-specific result keys.

    Returns
    -------
    dict[str, Any]
        The complete result payload.
    """
    params = module.params
    result: dict[str, typ.Any] = {
        "changed": entry.changed,
        "path": entry.path,
        "scope": params["scope"],
        "event": params["event"],
        "matcher": params.get("matcher"),
        "command": params["command"],
        "agent_executable": params["agent_executable"],
        "hooks": entry.data.get("hooks", {}),
    }
    if params["state"] == "present" or entry.reports_absent_hook:
        result["hook"] = entry.desired
    result.update(entry.extra)
    return result


# The schema every command-hook CLI declares, less ``scope``. It is one value
# rather than a per-module literal because Ansible fixes the parameter names
# and the unit suite pins the rendered spec, so the order is part of the
# contract and a module that restated it could drift from its peers.
_STANDARD_HOOK_ARGUMENTS: dict[str, typ.Any] = {
    "agent_executable": {"type": "path", "required": True},
    "validate_agent_executable": {"type": "bool", "default": False},
    "state": {
        "type": "str",
        "choices": ["present", "absent"],
        "default": "present",
    },
    "project_dir": {"type": "path"},
    "path": {"type": "path"},
    "event": {"type": "str", "required": True},
    "matcher": {"type": "str"},
    "command": {"type": "str", "required": True},
    "extra": {"type": "dict", "default": {}},
}


@dataclasses.dataclass(frozen=True, slots=True)
class HookModuleSpec:
    """Everything one command-hook CLI declares about itself.

    The body of a CLI-canonical hook module is the same five steps in the same
    order: build the definition, resolve the file, apply the entry, assemble
    the result, exit. Only the declaration differs, so it travels as one value
    rather than as five positional arguments of which three are ``str`` and
    two are ``Mapping``. Naming the fields keeps a caller from passing the
    field table where the locations were meant, and lets a reader see what a
    CLI declares without first reconstructing the ``main`` that consumes it.

    Attributes
    ----------
    locations : ScopedConfigLocations
        Where the CLI's file lives at each scope, and how a failed resolution
        is reported.
    fields : Mapping[str, str]
        Document key to module parameter name, in render order, for
        :func:`build_hook_definition`.
    optional_arguments : Mapping[str, Any]
        Argument-spec entries this CLI adds to the standard hook schema, such
        as the parameters a hook kind of its own takes.
    type_value : str
        Value of the leading ``type`` key in the hook definition.
    """

    locations: ScopedConfigLocations
    fields: cabc.Mapping[str, str]
    optional_arguments: cabc.Mapping[str, typ.Any] = dataclasses.field(
        default_factory=dict
    )
    type_value: str = "command"


def build_hook_argument_spec(spec: HookModuleSpec) -> dict[str, typ.Any]:
    """Build one command-hook CLI's Ansible argument specification.

    Each CLI declares its locations, its field table and any arguments of its
    own; the shared, ordering-sensitive schema is assembled here so a module
    cannot drift from it. ``scope`` is derived rather than declared: the
    choices are the scopes the CLI's ``locations`` can actually resolve, so a
    CLI that names a local file accepts ``local`` and one that does not never
    offers a scope that would only fail at run time.

    Parameters
    ----------
    spec : HookModuleSpec
        The CLI's declaration; ``locations`` supplies the scopes and
        ``optional_arguments`` what it adds to the standard schema.

    Returns
    -------
    dict[str, Any]
        The complete Ansible argument specification.

    Raises
    ------
    AssertionError
        If a CLI's extra arguments shadow a standard hook argument, which
        would silently change the schema the module declared.
    """  # ruff: ignore[docstring-extraneous-exception] - assertions raise it, which Pydoclint does not trace.
    arguments = {
        "scope": {
            "type": "str",
            "choices": _scope_choices(spec.locations),
            "default": "user",
        },
        **_STANDARD_HOOK_ARGUMENTS,
    }
    collisions = sorted(spec.optional_arguments.keys() & arguments.keys())
    assert not collisions, (  # ruff: ignore[assert] - a module-authoring error must stop import
        f"hook arguments shadow the shared schema: {collisions}"
    )
    arguments.update(spec.optional_arguments)
    return arguments


def _scope_choices(locations: ScopedConfigLocations) -> list[str]:
    """Return the scopes one CLI's declared locations can resolve.

    Returns
    -------
    list[str]
        The usable scope labels, in the order a resolver should consider them.
    """
    choices = ["user", "project"]
    if locations.local_relative_path is not None:
        choices.append("local")
    return choices
