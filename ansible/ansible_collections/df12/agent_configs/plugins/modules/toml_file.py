#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage TOML configuration files for the agentic agent_configs collection.

This Ansible module expands the requested ``path`` with ``expand_path``, reads
existing content with ``read_text``, parses and updates nested TOML values, and
persists changed documents with ``atomic_write_text``. Callers provide a target
path, dot-separated key, optional value, state, and mode; the module returns the
managed key and changed status. Side effects are limited to creating, updating
or chmoding the target TOML file, its parent directory, and its sibling lock
file, and expected read, TOML parse, write, chmod and lock failures are
reported through ``module.fail_json``.

The whole read-modify-write cycle holds an exclusive advisory lock on the
sibling ``<name>.lock`` file, so cooperative processes on the same host take
turns instead of losing each other's updates. The lock survives the atomic
replacement write, but it does not protect files shared over NFS, or writers
that ignore it.

Outside check mode, a present-state run creates the parent directory and a
persistent sibling lock file before it knows whether the document will change.
Check mode creates neither. An absent-state run whose parent directory is
missing has nothing to change, so it reports no change without taking the lock.
"""

from __future__ import annotations

import dataclasses
import tomllib
import typing as typ

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_toml_read as _toml_read,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_mode,
    structured_transaction,
    toml_keys,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.config_io import (
    expand_path,
    log_operation,
    read_text,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.toml_keys import (
    CheckModeToml as CheckModeToml,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.toml_keys import (
    get_parent as get_parent,
)

if typ.TYPE_CHECKING:
    import types

DOCUMENTATION = r"""
---
module: toml_file
short_description: Manage a value inside a TOML file
version_added: "1.0.0"
description:
  - Manage nested values inside a TOML file using C(tomlkit) instead of raw text blocks.
  - Dot-separated keys address nested tables. Escape literal dots as C(\.).
options:
  path:
    description:
      - TOML file to manage.
    type: path
    required: true
  key:
    description:
      - Dot-separated key path to manage.
    type: str
    required: true
  value:
    description:
      - Value to write when C(state=present).
    type: raw
  state:
    description:
      - Whether the key should exist.
    type: str
    choices: [present, absent]
    default: present
  mode:
    description:
      - Optional file mode to enforce after writing or when the file already exists.
    type: str
author:
  - Leynos Project
"""

EXAMPLES = r"""
# Codex's environment variables have their own module,
# df12.agent_configs.codex_cli_env.
- name: Enable a Codex feature
  df12.agent_configs.toml_file:
    path: ~/.codex/config.toml
    key: features.goals
    value: true
    mode: '0600'
"""

RETURN = r"""
path:
  description: Managed TOML file path.
  returned: always
  type: str
key:
  description: Managed key path.
  returned: always
  type: str
"""


# The format names this module reports under, declared once so its log
# operations and its failure messages cannot disagree.
MANAGED_FILE = file_mode.ManagedFile(log_name="toml_file", noun="TOML file", path="")


def import_tomlkit(
    module: AnsibleModule,
) -> tuple[types.ModuleType | type[CheckModeToml], type[Exception]]:
    """Import ``tomlkit`` and its parse error type or fail clearly.

    Parameters
    ----------
    module : AnsibleModule
        Module used to choose the check-mode fallback or report a missing runtime
        dependency.

    Returns
    -------
    tuple[types.ModuleType | type[CheckModeToml], type[Exception]]
        A pair containing the TOML engine and its parse-error type.
    """
    try:
        import tomlkit
        from tomlkit.exceptions import ParseError
    except ImportError:
        if module.check_mode:
            return CheckModeToml, tomllib.TOMLDecodeError
        module.fail_json(
            msg=(
                "The toml_file module requires the tomlkit Python package "
                "on the target host"
            )
        )
    return tomlkit, ParseError


def load_document(
    module: AnsibleModule,
    tomlkit: types.ModuleType | type[CheckModeToml],
    parse_error: type[Exception],
    path: str,
) -> tuple[dict, bool]:
    """Load a TOML document, returning an empty document when absent.

    Parameters
    ----------
    module : AnsibleModule
        Module used to report parse failures.
    tomlkit : module or type[CheckModeToml]
        TOML engine returned by import_tomlkit.
    parse_error : type[Exception]
        Exception class raised by the selected engine for invalid TOML.
    path : str
        TOML file path to read.

    Returns
    -------
    tuple[dict, bool]
        A pair containing the parsed document and whether a legacy sccache block was
        removed.
    """
    content = read_text(path)
    if content is None:
        return tomlkit.document(), False
    content, removed_legacy_block = _toml_read.strip_legacy_sccache_env_block(content)
    try:
        return tomlkit.parse(content), removed_legacy_block
    except parse_error as exc:
        return module.fail_json(msg=f"Failed to parse TOML file {path}: {exc}")


@dataclasses.dataclass(slots=True)
class _TomlPlanInput:
    """Inputs selected for one TOML key update."""

    path: str
    parts: list[str]
    desired_mode: int | None


@dataclasses.dataclass(slots=True)
class _TomlChange:
    """Planned document for one key, alongside the shared publication plan.

    The document is TOML-specific and stays here; the change status, mode,
    reported value and deferred render are the shape both structured-file
    modules publish, so those come from :class:`PlannedPublication` rather
    than being restated.
    """

    document: dict
    publication: file_mode.PlannedPublication


def _plan_change(
    module: AnsibleModule,
    tomlkit: types.ModuleType | type[CheckModeToml],
    parse_error: type[Exception],
    selection: _TomlPlanInput,
) -> _TomlChange:
    """Read and plan the selected key mutation without publishing it.

    Returns
    -------
    _TomlChange
        Modified in-memory document and the exact planned mode/value result.
    """
    try:
        document, removed_legacy_block = load_document(
            module, tomlkit, parse_error, selection.path
        )
    except OSError as exc:
        module.fail_json(msg=f"Failed to read TOML file {selection.path}: {exc}")
    log_operation(module, MANAGED_FILE.log_name, action="read", path=selection.path)
    parent = toml_keys.get_parent(
        module,
        tomlkit,
        document,
        parts=selection.parts,
        create_missing=module.params["state"] == "present",
    )
    return _TomlChange(
        document=document,
        publication=file_mode.PlannedPublication(
            changed=(
                file_mode.update_key(module, parent, selection.parts[-1])
                or removed_legacy_block
            ),
            desired_mode=selection.desired_mode,
            # ``exit_json`` rebuilds containers as ``type(value)()``, which a
            # tomlkit array or table does not support; report plain data.
            value=_toml_read.unwrap_toml(
                typ.cast("dict", parent).get(selection.parts[-1])
            )
            if module.params["state"] == "present"
            else None,
            render=lambda: typ.cast("types.ModuleType", tomlkit).dumps(document),
        ),
    )


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(
        argument_spec=file_mode.structured_file_argument_spec(),
        supports_check_mode=True,
    )

    tomlkit, parse_error = import_tomlkit(module)
    path = expand_path(module.params["path"])
    selection = _TomlPlanInput(
        path=path,
        parts=file_mode.split_selected_key(module),
        desired_mode=file_mode.resolve_octal_mode(module, module.params.get("mode")),
    )

    def plan() -> file_mode.PlannedPublication:
        """Parse the document and decide the selected key's change.

        Returns
        -------
        file_mode.PlannedPublication
            The change status, mode, reported value and deferred render.
        """
        change = _plan_change(
            module,
            tomlkit,
            parse_error,
            selection,
        )

        return change.publication

    structured_transaction.publish_locked(module, MANAGED_FILE, selection.path, plan)


if __name__ == "__main__":
    main()
