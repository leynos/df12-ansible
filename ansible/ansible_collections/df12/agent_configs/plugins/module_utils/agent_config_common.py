"""Expose the collection's established configuration utility imports.

Implementations are grouped by their file format or resource responsibility.
Agent modules continue importing this facade while helper dependencies remain
acyclic and independently testable.
"""

from .config_hooks import (
    _ensure_hook_group as _ensure_hook_group,
)
from .config_hooks import (
    _find_hook_group_index as _find_hook_group_index,
)
from .config_hooks import (
    _find_hook_index as _find_hook_index,
)
from .config_hooks import (
    _get_hook_list as _get_hook_list,
)
from .config_hooks import (
    _hook_group_matches as _hook_group_matches,
)
from .config_hooks import (
    _hook_identity_matches as _hook_identity_matches,
)
from .config_hooks import (
    _prune_empty_hook_roots as _prune_empty_hook_roots,
)
from .config_hooks import (
    _remove_hook_json_group as _remove_hook_json_group,
)
from .config_hooks import (
    _upsert_hook_json_group as _upsert_hook_json_group,
)
from .config_hooks import (
    manage_hook_json as manage_hook_json,
)
from .config_io import (
    FileLockError as FileLockError,
)
from .config_io import (
    _state_transition as _state_transition,
)
from .config_io import (
    atomic_write_text as atomic_write_text,
)
from .config_io import (
    deep_copy as deep_copy,
)
from .config_io import (
    dump_json as dump_json,
)
from .config_io import (
    ensure_directory as ensure_directory,
)
from .config_io import (
    ensure_unicode_text as ensure_unicode_text,
)
from .config_io import (
    expand_path as expand_path,
)
from .config_io import (
    fail_with_io_error as fail_with_io_error,
)
from .config_io import (
    file_lock as file_lock,
)
from .config_io import (
    load_json_file as load_json_file,
)
from .config_io import (
    load_json_file_or_fail as load_json_file_or_fail,
)
from .config_io import (
    log_operation as log_operation,
)
from .config_io import (
    read_text as read_text,
)
from .config_io import (
    remove_path as remove_path,
)
from .config_io import (
    write_json_if_changed as write_json_if_changed,
)
from .config_io import (
    write_text_if_changed as write_text_if_changed,
)
from .config_mapping import clean_dict as clean_dict
from .config_markdown import (
    _resolve_executable_path as _resolve_executable_path,
)
from .config_markdown import (
    manage_directory_markdown_resource as manage_directory_markdown_resource,
)
from .config_markdown import (
    manage_markdown_file as manage_markdown_file,
)
from .config_markdown import (
    merge_dicts as merge_dicts,
)
from .config_markdown import (
    normalize_mapping_order as normalize_mapping_order,
)
from .config_markdown import (
    render_markdown as render_markdown,
)
from .config_markdown import (
    slugify as slugify,
)
from .config_markdown import (
    validate_executable as validate_executable,
)
from .config_markdown import (
    yaml_dump as yaml_dump,
)
from .config_markdown import (
    yaml_scalar as yaml_scalar,
)
from .config_module_lock import (
    absent_state_skips_transaction as absent_state_skips_transaction,
)
from .config_module_lock import (
    module_file_lock as module_file_lock,
)
from .config_module_lock import (
    parent_missing_for_absent as parent_missing_for_absent,
)
from .config_named_json import (
    manage_named_json_entry as manage_named_json_entry,
)
from .config_named_json import (
    manage_named_json_entry_with_prior as manage_named_json_entry_with_prior,
)
from .config_named_toml import (
    _apply_named_toml_entry_state as _apply_named_toml_entry_state,
)
from .config_named_toml import (
    _commit_toml_entry as _commit_toml_entry,
)
from .config_named_toml import (
    _validate_toml_root as _validate_toml_root,
)
from .config_named_toml import (
    manage_named_toml_entry as manage_named_toml_entry,
)
from .config_named_yaml import (
    _remove_named_yaml_entry as _remove_named_yaml_entry,
)
from .config_named_yaml import (
    _upsert_named_yaml_entry as _upsert_named_yaml_entry,
)
from .config_named_yaml import (
    manage_named_yaml_entry as manage_named_yaml_entry,
)
from .config_paths import (
    ScopedConfigLocations as ScopedConfigLocations,
)
from .config_paths import (
    SlugScopedLocations as SlugScopedLocations,
)
from .config_paths import (
    resolve_or_fail as resolve_or_fail,
)
from .config_paths import (
    resolve_relative_config_file as resolve_relative_config_file,
)
from .config_paths import (
    resolve_scoped_config_or_fail as resolve_scoped_config_or_fail,
)
from .config_paths import (
    resolve_scoped_config_path as resolve_scoped_config_path,
)
from .config_paths import (
    resolve_slug_scoped_or_fail as resolve_slug_scoped_or_fail,
)
from .config_paths import (
    resolve_slug_scoped_path as resolve_slug_scoped_path,
)
from .config_toml_read import (
    LEGACY_SCCACHE_ENV_BLOCK_RE as LEGACY_SCCACHE_ENV_BLOCK_RE,
)
from .config_toml_read import (
    _CheckModeTomlkit as _CheckModeTomlkit,
)
from .config_toml_read import (
    _render_toml as _render_toml,
)
from .config_toml_read import (
    import_tomlkit as import_tomlkit,
)
from .config_toml_read import (
    load_toml_file as load_toml_file,
)
from .config_toml_read import (
    strip_legacy_sccache_env_block as strip_legacy_sccache_env_block,
)
from .config_toml_read import (
    unwrap_toml as unwrap_toml,
)
from .config_toml_read import (
    write_toml_if_changed as write_toml_if_changed,
)
from .config_toml_render import (
    _is_list_of_dicts as _is_list_of_dicts,
)
from .config_toml_render import (
    _toml_key as _toml_key,
)
from .config_toml_render import (
    _toml_render_table as _toml_render_table,
)
from .config_toml_render import (
    _toml_scalar as _toml_scalar,
)
from .config_toml_render import (
    _toml_value as _toml_value,
)
from .config_toml_render import (
    dump_toml as dump_toml,
)
from .config_types import (
    ChangeSet as ChangeSet,
)
from .config_types import (
    ConfigurationMapping as ConfigurationMapping,
)
from .config_types import (
    ConfigurationScalar as ConfigurationScalar,
)
from .config_types import (
    ConfigurationValue as ConfigurationValue,
)
from .config_types import (
    TomlMapping as TomlMapping,
)
from .config_types import (
    TomlScalar as TomlScalar,
)
from .config_types import (
    TomlValue as TomlValue,
)
from .config_yaml import (
    _YAML_MISSING_MSG as _YAML_MISSING_MSG,
)
from .config_yaml import (
    _YAML_UNICODE_LINE_BREAKS as _YAML_UNICODE_LINE_BREAKS,
)
from .config_yaml import (
    _get_yaml_dumper_class as _get_yaml_dumper_class,
)
from .config_yaml import (
    _import_yaml as _import_yaml,
)
from .config_yaml import (
    _represent_str_preserving_line_breaks as _represent_str_preserving_line_breaks,
)
from .config_yaml import (
    _require_yaml as _require_yaml,
)
from .config_yaml import (
    dump_yaml as dump_yaml,
)
from .config_yaml import (
    load_yaml_file as load_yaml_file,
)
from .config_yaml import (
    write_yaml_if_changed as write_yaml_if_changed,
)
