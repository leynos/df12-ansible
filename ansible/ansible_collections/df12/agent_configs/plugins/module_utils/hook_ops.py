"""Implementation helpers for the DeepSeek-TUI hook module.

The read-modify-write cycle holds an exclusive advisory lock on the sibling
``<name>.lock`` file, so cooperative processes on the same host take turns
instead of losing each other's updates. The lock survives the atomic
replacement write, but it does not protect files shared over NFS, or writers
that ignore it.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)

from .deepseek_tui_hook_shape import (
    _as_hook_entry as _as_hook_entry,
)
from .deepseek_tui_hook_shape import (
    _is_tomlkit_container as _is_tomlkit_container,
)
from .deepseek_tui_hook_shape import (
    _new_hook_entry_list as _new_hook_entry_list,
)
from .deepseek_tui_hook_shape import (
    _unwrap_hook as _unwrap_hook,
)
from .deepseek_tui_hook_shape import (
    ensure_hook_entries as ensure_hook_entries,
)
from .deepseek_tui_hook_shape import (
    ensure_hook_toml_shape as ensure_hook_toml_shape,
)
from .deepseek_tui_hook_shape import (
    ensure_hooks_root as ensure_hooks_root,
)

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


GLOBAL_HOOK_OPTION_KEYS = frozenset({"enabled", "default_timeout_secs", "working_dir"})

MANAGED_KEYS = frozenset({
    "event",
    "command",
    "name",
    "condition",
    "timeout_secs",
    "background",
    "continue_on_error",
})
MANAGED_HOOK_FIELDS = MANAGED_KEYS


@dataclasses.dataclass(frozen=True, slots=True)
class HookParams:
    """Value object encapsulating the fields of a single DeepSeek-TUI hook."""

    event: str
    command: str
    name: str | None = None
    condition: dict[str, typ.Any] | None = None
    timeout_secs: int | None = None
    background: bool | None = None
    continue_on_error: bool | None = None
    extra: dict[str, typ.Any] = dataclasses.field(default_factory=dict)


def build_hook_definition(params: HookParams) -> dict[str, typ.Any]:
    """Build a DeepSeek-TUI hook definition from domain parameters.

    Returns
    -------
    dict[str, Any]
        The cleaned hook definition assembled from the module parameters.
    """
    desired: dict[str, typ.Any] = {
        "event": params.event,
        "command": params.command,
        "name": params.name,
        "condition": params.condition,
        "timeout_secs": params.timeout_secs,
        "background": params.background,
        "continue_on_error": params.continue_on_error,
    }
    desired.update({
        key: value for key, value in params.extra.items() if key not in MANAGED_KEYS
    })
    return _agent_config_common.clean_dict(desired)


def hook_identity_matches(
    existing: cabc.Mapping[str, typ.Any], desired: dict[str, typ.Any]
) -> bool:
    """Return whether two hook entries represent the same managed hook.

    Returns
    -------
    bool
        Whether the existing and desired hook identify the same managed
        hook.
    """
    if existing.get("event") != desired.get("event"):
        return False
    if desired.get("name") is not None or existing.get("name") is not None:
        return existing.get("name") == desired.get("name")
    return existing.get("command") == desired.get("command")


def hook_without_managed_identity(hook: object, desired: dict[str, typ.Any]) -> bool:
    """Return whether an existing hook should be retained.

    Returns
    -------
    bool
        Whether the existing hook does not match the desired managed
        identity.
    """
    unwrapped = _unwrap_hook(hook)
    return not (
        isinstance(unwrapped, cabc.Mapping)
        and hook_identity_matches(unwrapped, desired)
    )


def apply_global_hook_options(
    hooks_root: cabc.MutableMapping[str, typ.Any],
    *,
    enabled: bool | None,
    default_timeout_secs: int | None,
    working_dir: str | None,
) -> bool:
    """Apply optional global DeepSeek-TUI hook settings.

    Returns
    -------
    bool
        Whether global hook options were added or changed.
    """
    changed = False
    for param_name, value in (
        ("enabled", enabled),
        ("default_timeout_secs", default_timeout_secs),
        ("working_dir", working_dir),
    ):
        if value is None:
            continue
        if hooks_root.get(param_name) != value:
            hooks_root[param_name] = value
            changed = True
    return changed


def _apply_present_hook(
    hook_entries: cabc.MutableSequence[object],
    desired_hook: dict[str, typ.Any],
) -> bool:
    """Upsert *desired_hook* into *hook_entries*; return True if a change was made.

    Returns
    -------
    bool
        Whether adding or updating the desired hook changed the entry
        sequence.
    """
    for index, hook in enumerate(hook_entries):
        existing = _unwrap_hook(hook)
        if isinstance(existing, cabc.Mapping) and hook_identity_matches(
            existing, desired_hook
        ):
            if existing != desired_hook:
                hook_entries[index] = _as_hook_entry(hook_entries, desired_hook)
                return True
            return False
    hook_entries.append(_as_hook_entry(hook_entries, desired_hook))
    return True


def _apply_absent_hook(
    hooks_root: cabc.MutableMapping[str, typ.Any],
    data: cabc.MutableMapping[str, typ.Any],
    hook_entries: cabc.MutableSequence[object],
    desired_hook: dict[str, typ.Any],
) -> bool:
    """Remove any hook matching *desired_hook*; prune empty containers.

    Returns True if the hook list was modified.

    Returns
    -------
    bool
        Whether a matching hook was removed from the document.
    """
    retained = [
        hook
        for hook in hook_entries
        if hook_without_managed_identity(hook, desired_hook)
    ]
    if len(retained) == len(hook_entries):
        return False
    if _is_tomlkit_container(hook_entries):
        import tomlkit

        new_entries = tomlkit.aot()
        for hook in retained:
            new_entries.append(hook)
        hooks_root["hooks"] = new_entries
    else:
        hooks_root["hooks"] = retained
    if not hooks_root.get("hooks"):
        hooks_root.pop("hooks", None)
    if not hooks_root:
        data.pop("hooks", None)
    return True


@dataclasses.dataclass(frozen=True, slots=True)
class HookChangeState:
    """State captured before persisting hook TOML changes."""

    changed: bool
    removed_legacy_block: bool
    existed_before: bool


def _persist_hook_changes(
    module: AnsibleModule,
    path: str,
    data: cabc.MutableMapping[str, typ.Any],
    hook_state: HookChangeState,
) -> tuple[bool, dict[str, typ.Any], bool]:
    """Write TOML to disk (unless check mode) when pending changes exist.

    Returns
    -------
    tuple[bool, dict[str, Any], bool]
        A tuple of the changed flag, resulting TOML data, and whether hook
        entries existed before the operation.
    """
    changed = hook_state.changed
    if changed or hook_state.removed_legacy_block:
        if module.check_mode:
            return (
                True,
                _agent_config_common.unwrap_toml(data),
                hook_state.existed_before,
            )
        if hook_state.removed_legacy_block:
            changed = True
        _agent_config_common.write_toml_if_changed(module, path, data)
    return changed, _agent_config_common.unwrap_toml(data), hook_state.existed_before


@dataclasses.dataclass(frozen=True, slots=True)
class _HookPreState:
    """Snapshot of hook container existence captured before any mutation."""

    had_hooks_table: bool
    had_hook_entries: bool


def _had_hook_entries_before(data: cabc.Mapping[str, typ.Any]) -> bool:
    """Return whether the original TOML data contained a hooks.hooks list.

    Returns
    -------
    bool
        Whether the original document contained a hooks.hooks value.
    """
    hooks = data.get("hooks")
    return isinstance(hooks, cabc.Mapping) and "hooks" in hooks


def _hooks_list_is_missing_or_empty(hooks_root: object) -> bool:
    """Return True when hooks.hooks is absent or an empty list.

    Returns
    -------
    bool
        Whether the hooks list is absent or empty.
    """
    return isinstance(hooks_root, cabc.Mapping) and hooks_root.get("hooks") in (
        None,
        [],
    )


def _hooks_root_has_global_options(hooks_root: object) -> bool:
    """Return True when hooks_root contains explicit global hook options.

    Returns
    -------
    bool
        Whether the hooks table contains any recognized global option.
    """
    return isinstance(hooks_root, cabc.Mapping) and bool(
        GLOBAL_HOOK_OPTION_KEYS & hooks_root.keys()
    )


def _cleanup_absent_noop(
    state: str,
    pre_state: _HookPreState,
    data: cabc.MutableMapping[str, typ.Any],
) -> None:
    """Prune temporary TOML containers for an already-absent hook."""
    if state != "absent":
        return
    hooks_root = data.get("hooks")
    should_prune_entries = (
        not pre_state.had_hook_entries and _hooks_list_is_missing_or_empty(hooks_root)
    )
    if should_prune_entries and isinstance(hooks_root, cabc.MutableMapping):
        hooks_root.pop("hooks", None)
    if not pre_state.had_hooks_table and not _hooks_root_has_global_options(hooks_root):
        data.pop("hooks", None)


def manage_hook_toml(
    module: AnsibleModule,
    path: str,
    desired_hook: dict[str, typ.Any],
    state: str,
) -> tuple[bool, dict[str, typ.Any], bool]:
    """Create, update, or remove one DeepSeek-TUI hook in a TOML config file.

    Returns
    -------
    tuple[bool, dict[str, Any], bool]
        A tuple of the changed flag, resulting TOML data, and whether hook
        entries existed before the operation.
    """
    path = _agent_config_common.expand_path(path)
    has_global_options = any(
        module.params.get(option) is not None
        for option in ("enabled", "default_timeout_secs", "working_dir")
    )
    if _agent_config_common.absent_state_skips_transaction(
        module, path, state=state, has_global_options=has_global_options
    ):
        return False, {}, False
    with _agent_config_common.module_file_lock(module, path):
        return _manage_hook_toml_locked(module, path, desired_hook, state)


def _manage_hook_toml_locked(
    module: AnsibleModule,
    path: str,
    desired_hook: dict[str, typ.Any],
    state: str,
) -> tuple[bool, dict[str, typ.Any], bool]:
    """Apply a hook transaction while the caller holds the config lock.

    Returns
    -------
    tuple[bool, dict[str, Any], bool]
        A tuple of the changed flag, resulting TOML data, and whether hook
        entries existed before the operation.
    """
    data, removed_legacy_block = _agent_config_common.load_toml_file(module, path)
    data = ensure_hook_toml_shape(path, data)
    pre_state = _HookPreState(
        had_hooks_table="hooks" in data,
        had_hook_entries=_had_hook_entries_before(data),
    )
    hooks_root = ensure_hooks_root(path, data)
    hook_entries = ensure_hook_entries(path, hooks_root)

    existed_before = any(
        isinstance(unwrapped := _unwrap_hook(hook), cabc.Mapping)
        and hook_identity_matches(unwrapped, desired_hook)
        for hook in hook_entries
    )
    changed = apply_global_hook_options(
        hooks_root,
        enabled=module.params.get("enabled"),
        default_timeout_secs=module.params.get("default_timeout_secs"),
        working_dir=module.params.get("working_dir"),
    )

    if state == "present":
        changed |= _apply_present_hook(hook_entries, desired_hook)
    else:
        changed |= _apply_absent_hook(hooks_root, data, hook_entries, desired_hook)

    _cleanup_absent_noop(state, pre_state, data)

    hook_state = HookChangeState(
        changed=changed,
        removed_legacy_block=removed_legacy_block,
        existed_before=existed_before,
    )
    return _persist_hook_changes(module, path, data, hook_state)
