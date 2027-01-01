#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage the environment Codex gives its tool shells.

Codex passes the variables under ``shell_environment_policy.set`` to the
commands it runs. It ignores a top-level ``env`` table and warns about it in
every session, so every run of this module removes that table. This module is
the one place the collection edits Codex's environment variables.

Only the named variables change: other entries, comments and tables stay as
they are, including ``mcp_servers.<name>.env``. The read, change and write hold
the same advisory lock as the other configuration writers.
"""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_module_lock as _config_lock,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_toml_read as _toml_read,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_mode,
    toml_keys,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.config_io import (
    log_operation,
)

DOCUMENTATION = r"""
---
module: codex_cli_env
short_description: Manage the environment of Codex tool shells
version_added: "1.0.0"
description:
  - Writes and removes variables under C(shell_environment_policy.set) in a
    Codex C(config.toml), the table Codex passes to the commands it runs.
  - Removes the top-level C(env) table, which Codex ignores and warns about,
    with everything in it, whatever O(state) is. An empty table is removed too.
  - Other settings, comments and C(mcp_servers.<name>.env) are left alone.
options:
  variables:
    description:
      - Variables to manage, by name. Numbers and booleans are written as
        text, because Codex refuses to start on any other type. With O(state=absent) the
        names are removed and the values are ignored.
      - Values appear in diff output; set C(no_log) on the task for secrets.
    type: dict
    default: {}
  state:
    description:
      - Whether the named variables should exist.
    type: str
    choices: [present, absent]
    default: present
  scope:
    description:
      - Which Codex configuration to manage.
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root, required when O(scope=project).
    type: path
  path:
    description:
      - Exact C(config.toml) to manage.
      - Overrides O(scope) and O(project_dir).
    type: path
  mode:
    description:
      - Optional file mode to enforce. Without it an existing file keeps its
        mode and a new one is readable only by its owner.
    type: str
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Set variables for Codex tool shells
  df12.agent_configs.codex_cli_env:
    variables:
      SCCACHE_DIR: /home/example/.cache/sccache
      RUSTC_HEARTBEAT_SECS: "45"
    mode: '0600'

- name: Stop setting a variable for one project
  df12.agent_configs.codex_cli_env:
    scope: project
    project_dir: /srv/my-repo
    state: absent
    variables:
      SCCACHE_DIR: ''

- name: Only remove the table that Codex ignores
  df12.agent_configs.codex_cli_env:
"""

RETURN = r"""
path:
  description: Managed Codex config path.
  returned: always
  type: str
names:
  description: Names of the variables managed.
  returned: always
  type: list
  elements: str
env_removed:
  description: Whether the top-level C(env) table was, or would be, removed.
  returned: always
  type: bool
"""

MANAGED_FILE = file_mode.ManagedFile(
    log_name="codex_cli_env", noun="Codex config", path=""
)

_POLICY: typ.Final = "shell_environment_policy"


@dataclasses.dataclass(slots=True)
class _Plan:
    """The changed document and what changed in it."""

    document: dict
    before: dict[str, object]
    after: dict[str, object]
    changed: bool
    env_removed: bool


CONFIG_LOCATIONS = _agent_config_common.ScopedConfigLocations(
    user_path="~/.codex/config.toml",
    project_relative_path=str(Path(".codex") / "config.toml"),
    subject="Codex configuration path",
    addressed_by=("scope",),
)


def _text_values(module: AnsibleModule) -> dict[str, str]:
    """Return the requested variables with every value as text.

    Returns
    -------
    dict[str, str]
        The variables; values are empty when they are to be removed.
    """
    variables: dict[str, object] = module.params["variables"]
    if module.params["state"] == "absent":
        return dict.fromkeys(variables, "")
    values: dict[str, str] = {}
    for name, value in variables.items():
        if not isinstance(value, str | int | float):
            module.fail_json(msg=f"Variable '{name}' must be a single value")
        values[name] = str(value)
    return values


def _policy_table(
    module: AnsibleModule, document: dict, *, create: bool
) -> dict | None:
    """Return ``shell_environment_policy.set``, creating it when asked.

    Returns
    -------
    dict or None
        The table, or ``None`` when it is absent and not to be created.
    """
    engine, _ = _toml_read.import_tomlkit(module)
    # The last part stands for a variable; only its parents are traversed.
    return toml_keys.get_parent(
        module,
        # Both adapters supply the ``table`` factory the traversal calls.
        typ.cast("type[toml_keys.CheckModeToml]", engine),
        document,
        parts=[_POLICY, "set", "variable"],
        create_missing=create,
    )


def _apply(module: AnsibleModule, path: str, values: dict[str, str]) -> _Plan:
    """Read the document and change it in memory.

    Returns
    -------
    _Plan
        The changed document and what changed in it.
    """
    document, removed_block = _toml_read.load_toml_file(module, path)
    document = typ.cast("dict", document)
    env_removed = "env" in document
    before: dict[str, object] = {}
    after: dict[str, object] = {}
    if env_removed:
        env = document["env"]
        # Names only: the table's values never reached a tool shell.
        before["env"] = sorted(env) if hasattr(env, "keys") else "not a table"
        del document["env"]
    present = module.params["state"] == "present"
    found = _policy_table(module, document, create=present and bool(values))
    # Without a table there is nothing to remove, and nothing was asked to be set.
    table: dict = {} if found is None else found
    for name, value in values.items():
        old = table.get(name)
        if present and old != value:
            table[name] = value
            after[name] = value
        elif not present and old is not None:
            del table[name]
        else:
            continue
        if old is not None:
            before[name] = str(old)
    return _Plan(
        document=document,
        before=before,
        after=after,
        changed=any((before, after, removed_block, env_removed)),
        env_removed=env_removed,
    )


def _publish(
    module: AnsibleModule, path: str, values: dict[str, str]
) -> dict[str, object]:
    """Change the document under its lock and return the module result.

    Returns
    -------
    dict[str, object]
        The ``changed``, ``env_removed`` and ``diff`` result keys.
    """
    target = MANAGED_FILE.with_path(path)
    mode = file_mode.resolve_octal_mode(module, module.params.get("mode"))
    with _config_lock.module_file_lock(module, path):
        plan = _apply(module, path, values)
        if plan.changed and not module.check_mode:
            engine, _ = _toml_read.import_tomlkit(module)
            rendered = typ.cast("typ.Any", engine).dumps(plan.document)
            file_mode.publish_file(module, target, rendered, mode)
        changed_mode = file_mode.enforce_file_mode(module, target, mode)
    log_operation(
        module,
        MANAGED_FILE.log_name,
        action="changed" if plan.changed else "unchanged",
        path=path,
    )
    return {
        "changed": plan.changed or changed_mode,
        "env_removed": plan.env_removed,
        "diff": {"before": plan.before, "after": plan.after},
    }


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            "variables": {"type": "dict", "default": {}},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "scope": {
                "type": "str",
                "choices": ["user", "project"],
                "default": "user",
            },
            "project_dir": {"type": "path"},
            "path": {"type": "path"},
            "mode": {"type": "str"},
        },
        supports_check_mode=True,
    )
    path = _agent_config_common.resolve_scoped_config_or_fail(
        module, locations=CONFIG_LOCATIONS
    )

    values = _text_values(module)
    result: dict[str, object] = {"changed": False, "env_removed": False}
    # With no file there is no table to remove, and only new values write one.
    writes = module.params["state"] == "present" and bool(values)
    creates = writes and not _config_lock.absent_state_skips_transaction(
        module, path, state=module.params["state"]
    )
    if Path(path).exists() or creates:
        result = _publish(module, path, values)
    module.exit_json(path=path, names=sorted(values), **result)


if __name__ == "__main__":
    main()
