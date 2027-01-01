#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage JSON configuration files for the agent_configs collection.

This Ansible module expands the requested ``path`` with ``expand_path``, reads
an existing JSON object with ``load_json_file``, updates or removes one nested
key, and writes the rendered JSON back with ``atomic_write_text``. Inputs are
the target file path, a dot-separated key, an optional value, state, and mode.
Outputs report whether the managed value or mode changed. Expected validation,
parse, read, write, chmod and lock failures are returned through ``module.fail_json``
so playbook callers receive actionable Ansible errors.

The whole read-modify-write cycle holds an exclusive advisory lock on the
sibling ``<name>.lock`` file, so cooperative processes on the same host take
turns instead of losing each other's updates. The lock survives the atomic
replacement write, but it does not protect files shared over NFS, or writers
that ignore it.
"""

from __future__ import annotations

import json
import typing as typ

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_mode,
    structured_transaction,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.config_io import (
    dump_json as dump_json,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.config_io import (
    expand_path,
    load_json_file,
    log_operation,
)

DOCUMENTATION = r"""
---
module: json_file
short_description: Manage a value inside a JSON object file
version_added: "1.0.0"
description:
  - Manage nested values inside a JSON object file
    without treating the file as raw text.
  - Dot-separated keys address nested objects. Escape literal dots as C(\.).
  - A missing intermediate object is created. An intermediate key holding any
    other value, C(null) included, fails a C(state=present) task and leaves the
    file untouched. A C(state=absent) task removes nothing below a C(null).
options:
  path:
    description:
      - JSON file to manage.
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
- name: Configure Claude Code environment variable
  df12.agent_configs.json_file:
    path: ~/.claude/settings.json
    key: env.RUSTC_WRAPPER
    value: ~/.local/bin/notdeadyet
    mode: '0644'
"""

RETURN = r"""
path:
  description: Managed JSON file path.
  returned: always
  type: str
key:
  description: Managed key path.
  returned: always
  type: str
"""


# The format names this module reports under, declared once so its log
# operations and its failure messages cannot disagree.
MANAGED_FILE = file_mode.ManagedFile(log_name="json_file", noun="JSON file", path="")


def _child_object(
    module: AnsibleModule, parent: dict[str, typ.Any], part: str
) -> dict[str, typ.Any]:
    """Select or create one child object while validating its existing type.

    An explicit ``null`` is the owner's value, not a missing key, so it is not
    replaced. A removal finds nothing below it.

    Returns
    -------
    dict[str, Any]
        The validated child object.
    """
    if part not in parent:
        parent[part] = {}
    child = parent[part]
    if child is None and module.params["state"] == "absent":
        return {}
    if not isinstance(child, dict):
        module.fail_json(msg=f"Expected '{part}' to be a JSON object")
    return child


def get_parent(
    module: AnsibleModule, data: dict[str, typ.Any], parts: list[str]
) -> dict[str, typ.Any]:
    """Return the parent JSON object for a key path, creating objects as needed.

    Parameters
    ----------
    module : AnsibleModule
        Module used to report a non-object intermediate value.
    data : dict[str, typ.Any]
        Root JSON object.
    parts : list[str]
        Path components; the final component is the leaf and is not traversed.

    Returns
    -------
    dict[str, typ.Any]
        The JSON object containing the final key component, creating missing
        intermediate objects.
    """
    parent = data
    for part in parts[:-1]:
        parent = _child_object(module, parent, part)
    return parent


def _load_config(module: AnsibleModule, path: str) -> dict[str, typ.Any]:
    """Read and validate the root JSON object.

    Returns
    -------
    dict
        Existing object or an empty root when the file is absent.
    """
    try:
        data = load_json_file(path, default={})
    except OSError as exc:
        module.fail_json(msg=f"Failed to read JSON file {path}: {exc}")
    except json.JSONDecodeError as exc:
        module.fail_json(msg=f"Failed to parse JSON file {path}: {exc}")
    if not isinstance(data, dict):
        module.fail_json(msg=f"Expected JSON object in {path}")
    log_operation(module, MANAGED_FILE.log_name, action="read", path=path)

    return typ.cast("dict[str, typ.Any]", data)


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(
        argument_spec=file_mode.structured_file_argument_spec(),
        supports_check_mode=True,
    )

    path = expand_path(module.params["path"])
    parts = file_mode.split_selected_key(module)
    desired_mode = file_mode.resolve_octal_mode(module, module.params.get("mode"))

    def plan() -> file_mode.PlannedPublication:
        """Read the document and decide the selected key's change.

        Returns
        -------
        file_mode.PlannedPublication
            The change status, mode, reported value and deferred render.
        """
        data = _load_config(module, path)

        parent = get_parent(module, data, parts)
        leaf = parts[-1]
        changed_value = file_mode.update_key(module, parent, leaf)

        return file_mode.PlannedPublication(
            changed=changed_value,
            desired_mode=desired_mode,
            value=parent.get(leaf) if module.params["state"] == "present" else None,
            render=lambda: dump_json(data),
        )

    structured_transaction.publish_locked(module, MANAGED_FILE, path, plan)


if __name__ == "__main__":
    main()
