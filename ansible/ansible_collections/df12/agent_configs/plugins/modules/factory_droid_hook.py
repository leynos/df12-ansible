#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Factory Droid command hooks in scoped settings files.

The factory_droid_hook.py Ansible module creates, updates, or removes Factory
Droid command hook entries in user, project, or local JSON settings files. Use
it to provision repeatable hook configuration for events such as ``PostToolUse``
or ``Stop`` by supplying a Factory Droid executable, an event, an optional
matcher, and the command that should run. The module builds the hook definition
with ``build_hook_definition`` and applies it through ``main`` using the shared
settings-file helpers.

Example playbook task::

    - name: Add a project Factory Droid edit hook
      df12.agent_configs.factory_droid_hook:
        agent_executable: /usr/local/bin/droid
        scope: project
        project_dir: /srv/my-repo
        event: PostToolUse
        matcher: Edit|Write
        command: /srv/my-repo/.factory/hooks/post-edit.sh
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_hooks as _config_hooks,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_paths as _config_paths,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
        ConfigurationMapping,
    )


DOCUMENTATION = r"""
---
module: factory_droid_hook
short_description: Manage Factory Droid command hooks
version_added: "1.0.0"
description:
  - Manage Factory Droid command hooks in user, project, or local settings files.
  - This module currently manages command hooks and requires an explicit Factory Droid
    executable path.
options:
  agent_executable:
    description:
      - Path to the Factory Droid executable associated with this hook configuration.
      - The current implementation stores and optionally validates this path, but edits
        the JSON settings file directly.
    type: path
    required: true
  validate_agent_executable:
    description:
      - Validate that C(agent_executable) exists and is executable.
    type: bool
    default: false
  state:
    description:
      - Whether the managed resource should exist.
    type: str
    choices: [present, absent]
    default: present
  scope:
    description:
      - Configuration scope.
      - C(local) writes to C(.factory/settings.local.json).
    type: str
    choices: [user, project, local]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project) or C(scope=local).
    type: path
  path:
    description:
      - Exact settings file to manage.
      - Overrides C(scope) and C(project_dir).
    type: path
  event:
    description:
      - Factory Droid hook event name.
    type: str
    required: true
  matcher:
    description:
      - Optional matcher expression for tool events.
    type: str
  command:
    description:
      - Shell command to execute for the hook.
      - This is also used as the hook identity within an event and matcher group.
    type: str
    required: true
  extra:
    description:
      - Additional raw keys to merge into the hook definition.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Add a Factory Droid PostToolUse hook
  df12.agent_configs.factory_droid_hook:
    agent_executable: /usr/local/bin/droid
    scope: project
    project_dir: /srv/my-repo
    event: PostToolUse
    matcher: Edit|Write
    command: /srv/my-repo/.factory/hooks/post-edit.sh

- name: Remove a Factory Droid hook
  df12.agent_configs.factory_droid_hook:
    agent_executable: /usr/local/bin/droid
    scope: user
    event: Stop
    command: /usr/local/bin/notify-droid-stop
    state: absent
"""

RETURN = r"""
path:
  description: Managed settings path.
  returned: always
  type: str
hook:
  description: Effective hook entry.
  returned: when state == 'present'
  type: dict
"""


SPEC = _config_hooks.HookModuleSpec(
    locations=_config_paths.ScopedConfigLocations(
        user_path="~/.factory/settings.json",
        project_relative_path=str(Path(".factory") / "settings.json"),
        subject="Factory Droid hook path",
        addressed_by=("event", "matcher", "scope"),
        local_relative_path=str(Path(".factory") / "settings.local.json"),
    ),
    fields={"command": "command"},
)


class FactoryDroidHookParams(typ.TypedDict):
    """Hook parameters read when building a Factory Droid hook definition.

    ``command`` is the entry the hook runs and is the one value the builder
    cannot derive.  ``extra`` holds operator-supplied JSON merged over the
    managed keys, so it stays an open mapping rather than a closed set of
    names, and a caller may omit it entirely.
    """

    command: str
    extra: typ.NotRequired[ConfigurationMapping]


def build_hook_definition(params: FactoryDroidHookParams) -> ConfigurationMapping:
    """Build a Factory Droid hook definition from plain parameters.

    Parameters
    ----------
    params : FactoryDroidHookParams
        Hook parameters: the command to run and any operator-supplied extras.

    Returns
    -------
    ConfigurationMapping
        Effective hook definition with ``None`` values removed.
    """
    desired: ConfigurationMapping = {
        "type": "command",
        "command": params["command"],
    }
    desired.update(params.get("extra") or {})
    return _agent_config_common.clean_dict(desired)


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec=_config_hooks.build_hook_argument_spec(SPEC),
        supports_check_mode=True,
    )

    try:
        _agent_config_common.validate_executable(
            module.params["agent_executable"],
            validate=module.params["validate_agent_executable"],
        )
        path = _agent_config_common.resolve_scoped_config_path(
            path=module.params.get("path"),
            scope=module.params["scope"],
            project_dir=module.params.get("project_dir"),
            user_path=SPEC.locations.user_path,
            project_relative_path=SPEC.locations.project_relative_path,
            local_relative_path=SPEC.locations.local_relative_path,
        )
    except ValueError as exc:
        module.fail_json(msg=str(exc))

    hook_params = typ.cast("FactoryDroidHookParams", module.params)
    desired = build_hook_definition(hook_params)
    changed, data = _config_hooks.manage_hook_entry(
        module,
        path=path,
        desired=desired,
    )

    result = _config_hooks.build_hook_result(
        module,
        _config_hooks.HookEntry(
            changed=changed,
            path=path,
            data=data,
            desired=desired,
            reports_absent_hook=True,
        ),
    )
    module.exit_json(**result)


if __name__ == "__main__":
    main()
