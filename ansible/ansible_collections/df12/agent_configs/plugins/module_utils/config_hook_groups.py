"""Mutate the hook groups of a JSON hook configuration document.

A JSON hooks document nests an event, a list of matcher groups, and inside each
group a list of hooks. Every operation on it is therefore the same shape --
find the group for a matcher, find the hook that shares the desired identity,
then insert, replace or remove it -- and the empty containers that operation
leaves behind are pruned the same way.

That engine lives here, separately from the CLI-facing helpers in
:mod:`config_hooks`, so the file holding the public per-CLI contract stays
readable on its own. The split is by responsibility rather than by size: this
module knows only about the document's nesting, while ``config_hooks`` knows
what a command hook is and how a CLI reports one back.

The read-modify-write cycle holds an exclusive advisory lock on the sibling
``<name>.lock`` file, so cooperative processes on the same host take turns
instead of losing each other's updates. The lock survives the atomic
replacement write, but it does not protect files shared over NFS, or writers
that ignore it.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .config_hook_types import (
        HookJsonSelectionOptions as HookJsonSelectionOptions,
    )
    from .config_hook_types import (
        HookListSelectionOptions as HookListSelectionOptions,
    )
    from .config_hook_types import (
        HookMutationOptions as HookMutationOptions,
    )
    from .config_hook_types import (
        HookRemovalSelectionOptions as HookRemovalSelectionOptions,
    )
    from .config_hook_types import (
        HookUpsertSelectionOptions as HookUpsertSelectionOptions,
    )
    from .config_types import ConfigModule, ConfigurationMapping, ConfigurationValue

from .config_io import (
    expand_path,
    load_json_file_or_fail,
    log_operation,
    write_json_if_changed,
)
from .config_module_lock import absent_state_skips_transaction, module_file_lock


def _hook_group_matches(group: ConfigurationMapping, matcher: str | None) -> bool:
    """Return whether a hook group matches a requested matcher.

    Returns
    -------
    bool
        Whether the group matcher equals matcher; a missing or empty matcher selects
        the default group.
    """
    group_matcher = group.get("matcher")
    if matcher in {None, ""}:
        if group_matcher is None:
            return True
        return isinstance(group_matcher, str) and not group_matcher
    return group_matcher == matcher


def _hook_identity_matches(
    existing: ConfigurationMapping,
    desired: ConfigurationMapping,
    identity_keys: cabc.Iterable[str],
) -> bool:
    """Return whether two hook definitions share the same identity fields.

    Returns
    -------
    bool
        Whether every configured identity field has the same value in both hook
        mappings.
    """
    return all(existing.get(key) == desired.get(key) for key in identity_keys)


def _find_hook_group_index(
    groups: list[ConfigurationValue], matcher: str | None
) -> int | None:
    """Find the hook group index for a matcher.

    Returns
    -------
    int | None
        The matching group index, or None when no group matches.
    """
    for idx, group in enumerate(groups):
        if isinstance(group, dict) and _hook_group_matches(group, matcher):
            return idx
    return None


def _get_hook_list(
    module: ConfigModule,
    group: ConfigurationMapping,
    path: str,
    **options: typ.Unpack[HookListSelectionOptions],
) -> list[ConfigurationValue]:
    """Get the hook list for a hook group.

    Returns
    -------
    list[ConfigurationValue]
        The group hook list, creating an empty list when create is true.
    """
    event = options["event"]
    hook_list = (
        group.setdefault("hooks", []) if options["create"] else group.get("hooks", [])
    )
    if not isinstance(hook_list, list):
        module.fail_json(msg=f"Expected hooks list under event {event} in {path}")
    return hook_list


def _ensure_hook_group(
    groups: list[ConfigurationValue],
    matcher: str | None,
    group_index: int | None,
) -> tuple[bool, ConfigurationMapping]:
    """Ensure a hook group exists for a matcher.

    Returns
    -------
    tuple[bool, ConfigurationMapping]
        A pair containing whether a group was created and the selected group mapping.
    """
    if group_index is not None:
        return False, typ.cast("ConfigurationMapping", groups[group_index])

    group: ConfigurationMapping = {"hooks": []}
    if matcher not in {None, ""}:
        group["matcher"] = matcher
    groups.append(group)
    return True, group


def _find_hook_index(
    hook_list: list[ConfigurationValue],
    desired_hook: ConfigurationMapping,
    identity_keys: cabc.Iterable[str],
) -> int | None:
    """Find the hook index for the desired hook identity.

    Returns
    -------
    int | None
        The matching hook index, or None when no hook shares the requested identity.
    """
    for idx, hook in enumerate(hook_list):
        if isinstance(hook, dict) and _hook_identity_matches(
            hook,
            desired_hook,
            identity_keys,
        ):
            return idx
    return None


def _upsert_hook_json_group(
    module: ConfigModule,
    groups: list[ConfigurationValue],
    group_index: int | None,
    **options: typ.Unpack[HookUpsertSelectionOptions],
) -> bool:
    """Upsert the desired hook into a hook group.

    Returns
    -------
    bool
        Whether the group or desired hook was added or updated.
    """
    matcher = options["matcher"]
    changed, group = _ensure_hook_group(groups, matcher, group_index)
    hook_list = _get_hook_list(
        module, group, options["path"], event=options["event"], create=True
    )
    existing_index = _find_hook_index(
        hook_list, options["desired_hook"], options["identity_keys"]
    )
    if existing_index is None:
        hook_list.append(options["desired_hook"])
        return True
    if hook_list[existing_index] != options["desired_hook"]:
        hook_list[existing_index] = options["desired_hook"]
        return True
    return changed


def _remove_hook_json_group(
    module: ConfigModule,
    groups: list[ConfigurationValue],
    group_index: int | None,
    **options: typ.Unpack[HookRemovalSelectionOptions],
) -> bool:
    """Remove the desired hook from a hook group.

    Returns
    -------
    bool
        Whether a matching hook was removed.
    """
    desired_hook = options["desired_hook"]
    if group_index is None:
        return False

    group = typ.cast("ConfigurationMapping", groups[group_index])
    hook_list = _get_hook_list(
        module, group, options["path"], event=options["event"], create=False
    )
    retained = [
        hook
        for hook in hook_list
        if not (
            isinstance(hook, dict)
            and _hook_identity_matches(hook, desired_hook, options["identity_keys"])
        )
    ]
    if retained == hook_list:
        return False

    group["hooks"] = retained
    if not retained:
        groups.pop(group_index)
    return True


def _prune_empty_hook_roots(
    data: ConfigurationMapping,
    hooks_root: ConfigurationMapping,
    event: str,
    groups: list[ConfigurationValue],
) -> None:
    """Prune empty hook roots from the configuration data."""
    if not groups:
        hooks_root.pop(event, None)
    if not hooks_root:
        data.pop("hooks", None)


def _load_hook_document(
    module: ConfigModule, path: str, event: str
) -> tuple[ConfigurationMapping, ConfigurationMapping, list[ConfigurationValue]]:
    """Load and validate the document, hook root, and selected event groups.

    Returns
    -------
    tuple
        The complete document, hook root, and event group list.
    """
    data = load_json_file_or_fail(module, path, default={})
    if not isinstance(data, dict):
        module.fail_json(msg=f"Expected JSON object in {path}")
    hooks_root = data.setdefault("hooks", {})
    if not isinstance(hooks_root, dict):
        module.fail_json(msg=f"Expected 'hooks' to be a JSON object in {path}")
    groups = hooks_root.setdefault(event, [])
    if not isinstance(groups, list):
        module.fail_json(msg=f"Expected hooks['{event}'] to be a list in {path}")

    return data, hooks_root, groups


def _change_hook_groups(
    module: ConfigModule,
    groups: list[ConfigurationValue],
    **options: typ.Unpack[HookMutationOptions],
) -> bool:
    """Apply the selected insertion or removal to validated event groups.

    Returns
    -------
    bool
        Whether the selected hook group changed.
    """
    index = _find_hook_group_index(groups, options["matcher"])
    context = {
        "desired_hook": options["desired_hook"],
        "identity_keys": options["identity_keys"],
        "event": options["event"],
        "path": options["path"],
    }
    if options["state"] == "present":
        return _upsert_hook_json_group(
            module,
            groups,
            index,
            matcher=options["matcher"],
            **typ.cast("HookRemovalSelectionOptions", context),
        )
    return _remove_hook_json_group(
        module,
        groups,
        index,
        **typ.cast("HookRemovalSelectionOptions", context),
    )


def manage_hook_json(
    module: ConfigModule,
    path: str,
    event: str,
    **options: typ.Unpack[HookJsonSelectionOptions],
) -> tuple[bool, ConfigurationMapping]:
    """Create, update, or remove a command hook in a JSON hook config file.

    Parameters
    ----------
    module : AnsibleModule
        Module used for check mode, logging, and failure reporting.
    path : str
        JSON hook configuration file to update.
    event : str
        Hook event whose group list is managed.
    matcher : str or None
        Matcher identifying the hook group; None or an empty string selects the
        default group.
    desired_hook : ConfigurationMapping
        Required options value containing the hook mapping to insert, replace, or
        remove.
    state : str
        Required options value selecting present or absent.
    identity_keys : Iterable[str]
        Required options value naming fields used to identify a hook within its group.

    Returns
    -------
    tuple[bool, ConfigurationMapping]
        A pair containing whether the file would change and the resulting JSON
        mapping.
    """
    path = expand_path(path)
    if absent_state_skips_transaction(module, path, state=options["state"]):
        return False, {}
    with module_file_lock(module, path):
        data, hooks_root, groups = _load_hook_document(module, path, event)
        changed = _change_hook_groups(module, groups, event=event, path=path, **options)
        if options["state"] != "present":
            _prune_empty_hook_roots(data, hooks_root, event, groups)

        if changed:
            if module.check_mode:
                log_operation(
                    module,
                    "manage_hook_json",
                    path=path,
                    event=event,
                    state=options["state"],
                    changed=True,
                    check_mode=True,
                )
                return True, data
            write_json_if_changed(module, path, data)
        log_operation(
            module,
            "manage_hook_json",
            path=path,
            event=event,
            state=options["state"],
            changed=changed,
        )
        return changed, data
