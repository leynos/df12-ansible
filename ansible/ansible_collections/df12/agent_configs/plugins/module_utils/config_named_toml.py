"""Provide collection-owned named toml configuration helpers.

The read-modify-write cycle holds an exclusive advisory lock on the sibling
``<name>.lock`` file, so cooperative processes on the same host take turns
instead of losing each other's updates. The lock survives the atomic
replacement write, but it does not protect files shared over NFS, or writers
that ignore it.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from .config_types import ConfigModule, TomlMapping

from .config_io import expand_path, log_operation
from .config_module_lock import absent_state_skips_transaction, module_file_lock
from .config_toml_read import load_toml_file, unwrap_toml, write_toml_if_changed


class ApplyNamedTomlEntryStateOptions(typ.TypedDict):
    """Related options for apply named toml entry state.

    Attributes
    ----------
    root_existed : bool
        Whether the root table existed before the operation.
    root_key : str
        Name of the top-level TOML table.
    name : str
        Named table key within the root.
    desired : TomlMapping or None
        Mapping stored for present state.
    state : str
        Selects insertion/replacement or removal and empty-root pruning.
    """

    root_existed: bool
    root_key: str

    name: str
    desired: TomlMapping | None
    state: str


class CommitTomlEntryOptions(typ.TypedDict):
    """Related options for commit toml entry.

    Attributes
    ----------
    state : str
        Requested state recorded in operation logs.
    data : TomlMapping
        Parsed document to return and, when needed, write.
    changed : bool
        Whether the named entry mutation changed the document.
    removed_legacy_block : bool
        Whether stripping the legacy sccache block must be persisted.
    """

    state: str
    data: TomlMapping
    changed: bool
    removed_legacy_block: bool


class ManageNamedTomlEntryOptions(typ.TypedDict):
    """Related options for manage named toml entry.

    Attributes
    ----------
    desired : TomlMapping or None
        Mapping stored for present state.
    state : str
        Selects present or absent state.
    """

    desired: TomlMapping | None
    state: str


def _validate_toml_root(
    data: object,
    root_key: str,
    path: str,
) -> tuple[TomlMapping, bool]:
    """Validate the TOML document structure and return the named root table.

    Returns ``(root, root_existed)`` where ``root_existed`` records whether
    *root_key* was present in *data*.  The check is a query: a missing root is
    returned as a new placeholder without inserting it, so *data* always keeps
    the shape it arrived with.  The caller observes ``root_existed is False``
    and attaches the returned table when it is about to write.

    Returns
    -------
    tuple[TomlMapping, bool]
        The root table and whether it was present.

    Raises
    ------
    TypeError
        If *data* is not a mapping, or if the entry at *root_key* is present
        but is not a mapping.  ``main()`` translates this into a failed module
        result.
    """
    if not isinstance(data, dict):
        msg = f"Expected TOML root object in {path}"
        raise TypeError(msg)
    root_existed = root_key in data
    if root_existed:
        root = data[root_key]
        if not isinstance(root, dict):
            msg = f"Expected '{root_key}' to be a table in {path}"
            raise TypeError(msg)
    else:
        root = {}
    return typ.cast("TomlMapping", root), root_existed


def _apply_named_toml_entry_state(
    data: TomlMapping,
    root: TomlMapping,
    **options: typ.Unpack[ApplyNamedTomlEntryStateOptions],
) -> bool:
    """Apply the present or absent mutation to a named entry in *root*.

    Returns ``True`` when the document was modified, ``False`` otherwise.
    Pruning a pre-existing empty root table is itself a change, so an absent
    removal that empties an on-disk ``root_key`` reports ``True`` even when
    the named entry was already gone.

    Returns
    -------
    bool
        Whether the selected named entry or its now-empty root table changed.
    """
    if options["state"] == "present":
        if root.get(options["name"]) != options["desired"]:
            root[options["name"]] = options["desired"]
            return True
        return False
    changed = False
    if options["name"] in root:
        del root[options["name"]]
        changed = True
    if not root:
        data.pop(options["root_key"], None)
        return changed or options["root_existed"]
    return changed


class TomlCommitSelectionOptions(CommitTomlEntryOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    name : str
        Selected resource content or identity, alongside the inherited options.
    """

    name: str


def _commit_toml_entry(
    module: ConfigModule,
    path: str,
    root_key: str,
    **options: typ.Unpack[TomlCommitSelectionOptions],
) -> tuple[bool, TomlMapping]:
    """Write, log, and return the final ``(changed, data)`` result.

    Handles the check-mode short-circuit and the legacy-block ``changed``
    promotion before persisting the document.

    Returns
    -------
    tuple[bool, TomlMapping]
        A pair containing whether the document changed and the plain mapping returned
        to Ansible.
    """
    name = options["name"]
    if options["changed"] or options["removed_legacy_block"]:
        if module.check_mode:
            log_operation(
                module,
                "manage_named_toml_entry",
                path=path,
                root_key=root_key,
                name=name,
                state=options["state"],
                changed=True,
                check_mode=True,
            )
            return True, unwrap_toml(options["data"])
        if options["removed_legacy_block"]:
            options["changed"] = True
        write_toml_if_changed(module, path, options["data"])
    log_operation(
        module,
        "manage_named_toml_entry",
        path=path,
        root_key=root_key,
        name=name,
        state=options["state"],
        changed=options["changed"],
    )
    return options["changed"], unwrap_toml(options["data"])


class NamedTomlSelectionOptions(ManageNamedTomlEntryOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    name : str
        Selected resource content or identity, alongside the inherited options.
    """

    name: str


def manage_named_toml_entry(
    module: ConfigModule,
    path: str,
    root_key: str,
    **options: typ.Unpack[NamedTomlSelectionOptions],
) -> tuple[bool, TomlMapping]:
    """Create, update, or remove a named table inside a TOML root table.

    Callers with no enclosing transaction use this entry point, and it enters
    the sibling advisory lock itself. A caller that already holds that lock,
    such as the Codex subagent registry transaction, calls
    :func:`manage_named_toml_entry_locked` instead; re-acquiring the lock here
    would block.

    Parameters
    ----------
    module : AnsibleModule
        Module used for check mode, logging, and failure reporting.
    path : str
        TOML file to update.
    root_key : str
        Top-level TOML table containing named entries.
    name : str
        Table key within the selected root.
    desired : TomlMapping or None
        Required options value for the table to store when state is present.
    state : str
        Required options value: present inserts or replaces the table; absent removes
        it.

    Returns
    -------
    tuple[bool, TomlMapping]
        A pair containing whether the document changed and its plain mapping, with
        TOML wrapper types removed.

    Examples
    --------
    ::

        changed, data = manage_named_toml_entry(
            module, config_path, "agents", name=slug,
            desired=entry, state="present",
        )
    """
    path = expand_path(path)
    if absent_state_skips_transaction(module, path, state=options["state"]):
        return False, {}
    with module_file_lock(module, path):
        return manage_named_toml_entry_locked(module, path, root_key, **options)


def manage_named_toml_entry_locked(
    module: ConfigModule,
    path: str,
    root_key: str,
    **options: typ.Unpack[NamedTomlSelectionOptions],
) -> tuple[bool, TomlMapping]:
    """Update a named TOML entry under a lock the caller already holds.

    Use this in a transaction that spans more than one file, such as the Codex
    subagent registry write paired with its per-subagent document. The caller
    must hold the sibling lock on *path* across every write this function
    performs. Acquiring the lock again here would block: each acquisition
    opens a new descriptor, and ``flock`` locks belong to the open file
    description, so a second exclusive lock on the same file never succeeds
    within the process.

    Parameters
    ----------
    module : AnsibleModule
        Module used for check mode, logging, and failure reporting.
    path : str
        TOML file to update; the caller holds the lock on its sibling.
    root_key : str
        Top-level TOML table containing named entries.
    name : str
        Table key within the selected root.
    desired : TomlMapping or None
        Table stored for present state.
    state : str
        ``present`` inserts or replaces the table; ``absent`` removes it.

    Returns
    -------
    tuple[bool, TomlMapping]
        Whether the document changed and its plain mapping.

    Examples
    --------
    ::

        with module_file_lock(module, config_path):
            changed, data = manage_named_toml_entry_locked(
                module, config_path, "agents", name=slug,
                desired=entry, state="present",
            )
    """
    name = options["name"]
    path = expand_path(path)
    data, removed_legacy_block = load_toml_file(module, path)
    root, root_existed = _validate_toml_root(data, root_key, path)
    changed = _apply_named_toml_entry_state(
        data,
        root,
        root_existed=root_existed,
        root_key=root_key,
        name=name,
        desired=options["desired"],
        state=options["state"],
    )
    if not root_existed and options["state"] == "present":
        data[root_key] = root
    return _commit_toml_entry(
        module,
        path,
        root_key,
        name=name,
        state=options["state"],
        data=data,
        changed=changed,
        removed_legacy_block=removed_legacy_block,
    )
