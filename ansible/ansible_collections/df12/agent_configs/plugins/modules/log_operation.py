#!/usr/bin/python
"""Emit structured logs for role-owned agent configuration operations.

This Ansible module is a thin wrapper around
``agent_config_common.log_operation`` for role tasks that do not otherwise run
through a custom ``agent_configs`` module. Roles such as Goose call it after
package-manager work so operator-visible task output and module-level
structured logs describe the same deployment step.
"""

from __future__ import annotations

import typing as typ

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)

# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)


DOCUMENTATION = r"""
---
module: log_operation
short_description: Emit a structured agent configuration operation log entry
version_added: "1.0.0"
description:
  - Emit a structured log entry through Ansible's module logging facility.
  - Use this for role-owned operations that do not run through a custom agent_configs
    module.
options:
  operation:
    description:
      - Stable operation name for the log entry.
    type: str
    required: true
  action:
    description:
      - Optional action name within the operation.
    type: str
  fields:
    description:
      - Additional structured fields to include in the log entry.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Log package dependency status
  df12.agent_configs.log_operation:
    operation: install_python_dependencies
    action: package
    fields:
      desired_packages: "{{ goose_python_system_packages }}"
      status: installed
"""

RETURN = r"""
operation:
  description: Operation name that was logged.
  returned: always
  type: str
action:
  description: Action name that was logged.
  returned: when supplied
  type: str
fields:
  description: Additional structured fields that were logged.
  returned: always
  type: dict
"""


RESERVED_FIELD_KEYS = frozenset({"action", "operation"})


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(
        argument_spec={
            "operation": {"type": "str", "required": True},
            "action": {"type": "str", "required": False},
            "fields": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )
    operation = typ.cast("str", module.params["operation"])
    action = typ.cast("str | None", module.params.get("action"))
    fields = typ.cast("dict[str, object]", module.params["fields"])
    conflicting_keys = sorted(RESERVED_FIELD_KEYS & fields.keys())
    if conflicting_keys:
        module.fail_json(
            msg=(
                "fields cannot contain reserved log_operation keys: "
                + ", ".join(conflicting_keys)
            )
        )
    _agent_config_common.log_operation(module, operation, action=action, **fields)
    module.exit_json(changed=False, operation=operation, action=action, fields=fields)


if __name__ == "__main__":
    main()
