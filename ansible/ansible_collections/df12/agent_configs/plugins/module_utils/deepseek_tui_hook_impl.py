"""Preserve imports for the relocated deepseek_tui_hook_impl utility.

Implementation and reuse scope are documented in hook_ops.
"""

from .hook_ops import (
    GLOBAL_HOOK_OPTION_KEYS as GLOBAL_HOOK_OPTION_KEYS,
)
from .hook_ops import (
    MANAGED_HOOK_FIELDS as MANAGED_HOOK_FIELDS,
)
from .hook_ops import (
    MANAGED_KEYS as MANAGED_KEYS,
)
from .hook_ops import (
    HookChangeState as HookChangeState,
)
from .hook_ops import (
    HookParams as HookParams,
)
from .hook_ops import (
    _apply_absent_hook as _apply_absent_hook,
)
from .hook_ops import (
    _apply_present_hook as _apply_present_hook,
)
from .hook_ops import (
    _as_hook_entry as _as_hook_entry,
)
from .hook_ops import (
    _cleanup_absent_noop as _cleanup_absent_noop,
)
from .hook_ops import (
    _had_hook_entries_before as _had_hook_entries_before,
)
from .hook_ops import (
    _HookPreState as _HookPreState,
)
from .hook_ops import (
    _hooks_list_is_missing_or_empty as _hooks_list_is_missing_or_empty,
)
from .hook_ops import (
    _hooks_root_has_global_options as _hooks_root_has_global_options,
)
from .hook_ops import (
    _is_tomlkit_container as _is_tomlkit_container,
)
from .hook_ops import (
    _new_hook_entry_list as _new_hook_entry_list,
)
from .hook_ops import (
    _persist_hook_changes as _persist_hook_changes,
)
from .hook_ops import (
    _unwrap_hook as _unwrap_hook,
)
from .hook_ops import (
    apply_global_hook_options as apply_global_hook_options,
)
from .hook_ops import (
    build_hook_definition as build_hook_definition,
)
from .hook_ops import (
    ensure_hook_entries as ensure_hook_entries,
)
from .hook_ops import (
    ensure_hook_toml_shape as ensure_hook_toml_shape,
)
from .hook_ops import (
    ensure_hooks_root as ensure_hooks_root,
)
from .hook_ops import (
    hook_identity_matches as hook_identity_matches,
)
from .hook_ops import (
    hook_without_managed_identity as hook_without_managed_identity,
)
from .hook_ops import (
    manage_hook_toml as manage_hook_toml,
)
