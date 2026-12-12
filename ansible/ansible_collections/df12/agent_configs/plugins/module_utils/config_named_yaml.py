"""Manage named mappings in YAML configuration files.

These managers load YAML, validate the selected root mapping, and apply one
named-entry change. They share root validation and check-mode publication with
the JSON managers; YAML loading and writing stay in the format-specific
helpers in :mod:`config_yaml`.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from .config_types import ConfigModule, ConfigurationMapping

from .config_io import expand_path
from .config_named_entry import (
    NamedEntryLocation,
    NamedEntryPublication,
    persist_named_entry,
)
from .config_validators import RootMappingLocation, validate_root_mapping
from .config_yaml import load_yaml_file, write_yaml_if_changed


class ManageNamedYamlEntryOptions(typ.TypedDict):
    """Related options for manage named yaml entry.

    Attributes
    ----------
    desired : ConfigurationMapping or None
        Mapping stored for a present entry.
    state : str
        Selects present or absent state.
    """

    desired: ConfigurationMapping | None
    state: str


def _upsert_named_yaml_entry(
    root: ConfigurationMapping,
    name: str,
    desired: ConfigurationMapping | None,
) -> bool:
    """Insert or update a named entry in a YAML root mapping; return True when changed.

    Returns
    -------
    bool
        Whether the named mapping was inserted or replaced.
    """
    if root.get(name) == desired:
        return False
    root[name] = desired
    return True


def _remove_named_yaml_entry(
    data: ConfigurationMapping,
    root: ConfigurationMapping,
    root_key: str,
    name: str,
) -> bool:
    """Remove a named entry and prune the root when empty; return True when changed.

    Returns
    -------
    bool
        Whether the named mapping was removed; an empty root key is pruned.
    """
    if name not in root:
        return False
    del root[name]
    if not root:
        data.pop(root_key, None)
    return True


class NamedYamlSelectionOptions(ManageNamedYamlEntryOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    name : str
        Selected resource content or identity, alongside the inherited options.
    """

    name: str


def manage_named_yaml_entry(
    module: ConfigModule,
    path: str,
    root_key: str,
    **options: typ.Unpack[NamedYamlSelectionOptions],
) -> tuple[bool, ConfigurationMapping]:
    """Create, update, or remove a named mapping inside a YAML root mapping.

    Sibling keys outside ``root_key[name]`` are preserved. Comments are not
    retained because PyYAML does not round-trip them; operator-managed values
    survive intact.

    Parameters
    ----------
    module : AnsibleModule
        Module used for check mode, logging, and failure reporting.
    path : str
        YAML file to update.
    root_key : str
        Top-level mapping key containing named entries.
    name : str
        Entry key within the selected root.
    desired : ConfigurationMapping or None
        Required options value for the mapping to store when state is present.
    state : str
        Required options value: present inserts or replaces the entry; absent removes
        it.

    Returns
    -------
    tuple[bool, ConfigurationMapping]
        A pair containing whether the document changed and the resulting YAML mapping.
    """
    name = options["name"]
    path = expand_path(path)
    loaded = load_yaml_file(module, path, default={})
    data, root, _ = validate_root_mapping(
        module,
        loaded,
        RootMappingLocation(
            root_key=root_key,
            path=path,
            document_noun="YAML mapping",
            root_noun="mapping",
        ),
    )
    if root is None:
        root = {}
        if options["state"] == "present":
            data[root_key] = root

    if options["state"] == "present":
        changed = _upsert_named_yaml_entry(root, name, options["desired"])
    else:
        changed = _remove_named_yaml_entry(data, root, root_key, name)

    changed = persist_named_entry(
        module,
        NamedEntryLocation(
            path=path,
            root_key=root_key,
            name=name,
            state=options["state"],
            operation="manage_named_yaml_entry",
        ),
        NamedEntryPublication(
            changed=changed,
            writer=write_yaml_if_changed,
            data=data,
        ),
    )
    return changed, data
