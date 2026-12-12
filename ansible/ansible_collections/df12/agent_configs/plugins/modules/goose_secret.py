#!/usr/bin/python
"""Manage goose secrets in secrets.yaml.

The goose_secret.py Ansible module upserts a single C(key -> value) entry into
goose's flat secret store at ``~/.config/goose/secrets.yaml`` by default. goose
resolves a custom provider's C(api_key_env) from the keyring or, on headless or
CI hosts where no keyring is available, from this file.

This module performs a read-modify-write on the shared C(secrets.yaml) file, so
serialise looped tasks with C(throttle: 1). The secret value is redacted in the
module result and the calling task should set C(no_log: true).
"""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)

# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)


DOCUMENTATION = r"""
---
module: goose_secret
short_description: Manage goose secrets in secrets.yaml
version_added: "1.0.0"
description:
  - Upsert or remove a flat C(key -> value) entry in goose's
    C(~/.config/goose/secrets.yaml).
  - goose resolves a custom provider's C(api_key_env) from this file on headless hosts.
  - >-
    Performs a read-modify-write on the shared file; serialise looped tasks with
    C(throttle: 1).
options:
  name:
    description:
      - Secret key (the environment-variable name referenced by C(api_key_env)).
    type: str
    required: true
  value:
    description:
      - Secret value to store. Required when C(state=present).
    type: str
  state:
    description:
      - Whether the secret should exist.
    type: str
    choices: [present, absent]
    default: present
  scope:
    description:
      - Configuration scope.
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project).
    type: path
  path:
    description:
      - Exact C(secrets.yaml) path to manage.
      - Overrides C(scope) and C(project_dir).
    type: path
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Store the DeepSeek API key for goose
  df12.agent_configs.goose_secret:
    name: DEEPSEEK_API_KEY
    value: "{{ goose_provider_keys.deepseek }}"
  no_log: true
  throttle: 1

- name: Remove a goose secret
  df12.agent_configs.goose_secret:
    name: DEEPSEEK_API_KEY
    state: absent
"""

RETURN = r"""
path:
  description: Managed secrets path.
  returned: always
  type: str
name:
  description: Secret key managed by this invocation.
  returned: always
  type: str
value:
  description: Redacted secret value.
  returned: when state == 'present'
  type: str
"""


# Where this resource lives, and how a failed resolution is reported.
SECRETS_LOCATIONS = _agent_config_common.ScopedConfigLocations(
    user_path="~/.config/goose/secrets.yaml",
    project_relative_path=str(Path(".goose") / "secrets.yaml"),
    subject="goose secrets path",
    addressed_by=("name", "scope"),
)


@dataclasses.dataclass(slots=True)
class SecretEntry:
    """Describe one flat Goose secret and its requested state.

    Attributes
    ----------
    name : str
        The key the secret is stored under in ``secrets.yaml``.
    value : str | None
        The secret to store when ``state`` is ``present``; ``None`` when the
        entry is being removed.
    state : str
        ``present`` to upsert the entry or ``absent`` to remove it.
    """

    name: str
    value: str | None
    state: str


def manage_secret(
    module: AnsibleModule,
    path: str,
    entry: SecretEntry,
) -> bool:
    """Upsert or remove a flat secret entry in secrets.yaml.

    Returns
    -------
    bool
        Whether the secret entry was added, changed, or removed.
    """
    path = _agent_config_common.expand_path(path)
    data = _agent_config_common.load_yaml_file(module, path, default={})
    if not isinstance(data, dict):
        return module.fail_json(msg=f"Expected YAML mapping in {path}")

    changed = False
    if entry.state == "present":
        if data.get(entry.name) != entry.value:
            data[entry.name] = entry.value
            changed = True
    elif entry.name in data:
        del data[entry.name]
        changed = True

    if changed and not module.check_mode:
        _agent_config_common.write_yaml_if_changed(module, path, data)

    _agent_config_common.log_operation(
        module,
        "goose_secret",
        path=path,
        name=entry.name,
        state=entry.state,
        changed=changed,
        check_mode=module.check_mode,
    )
    return changed


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str", "required": True},
            "value": {"type": "str", "no_log": True},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
            "project_dir": {"type": "path"},
            "path": {"type": "path"},
        },
        required_if=[["state", "present", ["value"]]],
        supports_check_mode=True,
    )

    path = _agent_config_common.resolve_scoped_config_or_fail(
        module, locations=SECRETS_LOCATIONS
    )
    changed = manage_secret(
        module=module,
        path=path,
        entry=SecretEntry(
            name=module.params["name"],
            value=module.params.get("value"),
            state=module.params["state"],
        ),
    )

    result: dict[str, typ.Any] = {
        "changed": changed,
        "path": path,
        "name": module.params["name"],
    }
    if module.params["state"] == "present":
        result["value"] = "REDACTED"

    module.exit_json(**result)


if __name__ == "__main__":
    main()
