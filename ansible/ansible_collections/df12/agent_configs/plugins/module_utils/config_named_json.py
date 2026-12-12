"""Manage named mappings in JSON configuration files.

These managers validate the selected root mapping and apply one named-entry
change. They share root validation and check-mode publication with the YAML
managers; JSON loading and writing use the format-specific helpers in
:mod:`config_io`.

The read-modify-write cycle holds an exclusive advisory lock on the sibling
``<name>.lock`` file, so cooperative processes on the same host take turns
instead of losing each other's updates. The lock survives the atomic
replacement write, but it does not protect files shared over NFS, or writers
that ignore it.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    from .config_types import ConfigModule, ConfigurationMapping

from .config_io import (
    expand_path,
    load_json_file_or_fail,
    write_json_if_changed,
)
from .config_module_lock import absent_state_skips_transaction, module_file_lock
from .config_named_entry import (
    NamedEntryLocation,
    NamedEntryPublication,
    persist_named_entry,
)
from .config_validators import RootMappingLocation, validate_root_mapping


class ManageNamedJsonEntryOptions(typ.TypedDict):
    """Related options for manage named json entry.

    Attributes
    ----------
    desired : ConfigurationMapping or None
        Mapping stored for a present entry.
    state : str
        Selects present or absent state.
    """

    desired: ConfigurationMapping | None
    state: str


def _update_entry(
    root: ConfigurationMapping,
    name: str,
    desired: ConfigurationMapping | None,
    state: str,
) -> bool:
    """Apply one named-entry mutation without publishing the document.

    Returns
    -------
    bool
        Whether the selected entry changed.
    """
    if state == "present":
        if root.get(name) != desired:
            root[name] = desired
            return True
    elif name in root:
        del root[name]
        return True

    return False


class NamedJsonSelectionOptions(ManageNamedJsonEntryOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    name : str
        Selected resource content or identity, alongside the inherited options.
    """

    name: str


@dataclasses.dataclass(frozen=True, slots=True)
class NamedJsonOutcome:
    """Outcome of one locked named-entry JSON transaction.

    Attributes
    ----------
    changed : bool
        Whether the document changed.
    data : ConfigurationMapping
        The resulting document.
    existed_before : bool
        Whether the entry existed in the document as read under the lock. A
        caller that reports a state transition must use this fact rather than
        a read taken before the lock, which another cooperative writer can
        overtake.
    """

    changed: bool
    data: ConfigurationMapping
    existed_before: bool


def manage_named_json_entry_with_prior(
    module: ConfigModule,
    path: str,
    root_key: str,
    **options: typ.Unpack[NamedJsonSelectionOptions],
) -> NamedJsonOutcome:
    """Create, update, or remove a named object and report prior existence.

    This is the form for a caller whose result derives from whether the entry
    already existed. The existence fact comes from the document read under the
    lock, so a cooperative writer that runs between the caller's start and the
    lock acquisition cannot make the reported transition disagree with the
    change actually published.

    Parameters
    ----------
    module : AnsibleModule
        Module used for check mode, logging, and failure reporting.
    path : str
        JSON file to update.
    root_key : str
        Top-level object key containing named entries.
    **options : NamedJsonSelectionOptions
        The entry name, desired mapping, and requested state.

    Returns
    -------
    NamedJsonOutcome
        The change, the resulting document, and whether the entry existed in
        the document read under the lock.
    """
    name = options["name"]
    path = expand_path(path)
    if absent_state_skips_transaction(module, path, state=options["state"]):
        return NamedJsonOutcome(changed=False, data={}, existed_before=False)
    with module_file_lock(module, path):
        loaded = load_json_file_or_fail(module, path, default={})
        data, root, _ = validate_root_mapping(
            module,
            loaded,
            RootMappingLocation(
                root_key=root_key,
                path=path,
                document_noun="JSON object",
                root_noun="JSON object",
            ),
        )
        existed_before = root is not None and name in root
        if root is None:
            root = {}
            if options["state"] == "present":
                data[root_key] = root

        changed = _update_entry(root, name, options["desired"], options["state"])
        if options["state"] != "present" and not root:
            data.pop(root_key, None)

        changed = persist_named_entry(
            module,
            NamedEntryLocation(
                path=path,
                root_key=root_key,
                name=name,
                state=options["state"],
                operation="manage_named_json_entry",
            ),
            NamedEntryPublication(
                changed=changed,
                writer=write_json_if_changed,
                data=data,
            ),
        )
    return NamedJsonOutcome(changed=changed, data=data, existed_before=existed_before)


def manage_named_json_entry(
    module: ConfigModule,
    path: str,
    root_key: str,
    **options: typ.Unpack[NamedJsonSelectionOptions],
) -> tuple[bool, ConfigurationMapping]:
    """Create, update, or remove a named object inside a JSON root object.

    Parameters
    ----------
    module : AnsibleModule
        Module used for check mode, logging, and failure reporting.
    path : str
        JSON file to update.
    root_key : str
        Top-level object key containing named entries.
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
        A pair containing whether the document changed and the resulting JSON
        mapping. A caller whose result reports whether the entry already
        existed must use :func:`manage_named_json_entry_with_prior`,
        because a read taken outside the lock can disagree with the change the
        locked transaction actually published.
    """
    outcome = manage_named_json_entry_with_prior(module, path, root_key, **options)
    return outcome.changed, outcome.data
