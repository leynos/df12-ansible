#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Claude Code hook entries in settings files.

This Ansible module creates, updates, or removes Claude Code command hooks in
user, project, or local settings JSON files. It is useful for provisioning
repeatable hook behaviour such as formatting after file edits, running stop
checks, or adding notification commands. Expected inputs include
``agent_executable``, ``event``, ``command``, optional ``matcher`` and hook
options, plus ``scope`` or an explicit ``path``; outputs include the managed
settings ``path`` and the effective hook entry when present.

Example playbook task::

    - name: Install a project PostToolUse hook
      df12.agent_configs.claude_code_hook:
        agent_executable: /home/alice/.local/bin/claude
        scope: project
        project_dir: /srv/my-repo
        event: PostToolUse
        matcher: Edit|Write
        command: /srv/my-repo/.claude/hooks/format.sh
"""

from __future__ import annotations

import typing as typ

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

DOCUMENTATION = r"""
---
module: claude_code_hook
short_description: Manage Claude Code command hooks
version_added: "1.0.0"
description:
  - Manage Claude Code command hooks in user, project, or local settings files.
  - This module currently manages command hooks and requires an explicit Claude
    executable path.
options:
  agent_executable:
    description:
      - Path to the Claude Code executable associated with this hook configuration.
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
      - C(local) writes to C(.claude/settings.local.json).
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
      - Claude Code hook event name.
    type: str
    required: true
  matcher:
    description:
      - Optional matcher regular expression for the event.
    type: str
  command:
    description:
      - Shell command to execute for the hook.
      - This is also used as the hook identity within an event and matcher group.
    type: str
    required: true
  timeout:
    description:
      - Optional timeout in seconds.
    type: int
  async:
    description:
      - Whether the hook should run asynchronously.
    type: bool
  shell:
    description:
      - Optional shell to use when invoking the hook.
    type: str
  if_condition:
    description:
      - Optional Claude Code hook C(if) expression.
    type: str
  extra:
    description:
      - Additional raw keys to merge into the hook definition.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Run a formatter after Claude edits files
  df12.agent_configs.claude_code_hook:
    agent_executable: /home/alice/.local/bin/claude
    scope: project
    project_dir: /srv/my-repo
    event: PostToolUse
    matcher: Edit|Write
    command: /srv/my-repo/.claude/hooks/format.sh
    timeout: 30

- name: Remove a Claude hook
  df12.agent_configs.claude_code_hook:
    agent_executable: /home/alice/.local/bin/claude
    scope: user
    event: Stop
    command: /usr/local/bin/notify-stop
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
        user_path="~/.claude/settings.json",
        project_relative_path=".claude/settings.json",
        subject="Claude Code hook path",
        addressed_by=("event", "matcher", "scope"),
        local_relative_path=".claude/settings.local.json",
    ),
    fields={
        "command": "command",
        "timeout": "timeout",
        "async": "async",
        "shell": "shell",
        "if": "if_condition",
    },
    # Unlike the other JSON hook CLIs, Claude Code's command hook carries a
    # timeout, an async flag, a shell and a conditional, so it declares those
    # four parameters. Its local scope follows from ``local_relative_path``.
    optional_arguments={
        "timeout": {"type": "int"},
        "async": {"type": "bool"},
        "shell": {"type": "str"},
        "if_condition": {"type": "str"},
    },
)


class ClaudeCodeHookParams(typ.TypedDict):
    """Claude Code hook parameters read by this module's pure helpers.

    ``command`` is required by ``argument_spec`` and is the hook's identity, so
    it is required here too. The rest are optional because the builder reads
    only the subset it needs. ``extra`` stays open because operators choose
    which additional keys the hook definition carries.
    """

    command: str
    timeout: typ.NotRequired[int | None]
    async_: typ.NotRequired[bool | None]
    shell: typ.NotRequired[str | None]
    if_condition: typ.NotRequired[str | None]
    extra: typ.NotRequired[_agent_config_common.ConfigurationMapping | None]


# Ansible names this parameter ``async``, a Python keyword. Keep the original
# parameter mapping intact for execution and expose an ``async_`` view to the
# typed pure builder.
def _as_params(raw: dict[str, object]) -> ClaudeCodeHookParams:
    """Expose Ansible's ``async`` parameter under a valid Python key.

    Returns
    -------
    ClaudeCodeHookParams
        Typed parameters with ``async`` also available as ``async_``.
    """
    params = dict(raw)
    if "async" in raw:
        params["async_"] = raw["async"]
    return typ.cast("ClaudeCodeHookParams", params)


def build_hook_definition(
    params: ClaudeCodeHookParams,
) -> _agent_config_common.ConfigurationMapping:
    """Build a Claude Code hook definition from plain parameters.

    Parameters
    ----------
    params : ClaudeCodeHookParams
        Module parameters describing the hook.

    Returns
    -------
    _agent_config_common.ConfigurationMapping
        Effective hook definition with ``None`` values removed.
    """
    desired = {
        "type": "command",
        "command": params["command"],
        "timeout": params.get("timeout"),
        "async": params.get("async_"),
        "shell": params.get("shell"),
        "if": params.get("if_condition"),
    }
    desired.update(params.get("extra") or {})
    return _agent_config_common.clean_dict(desired)


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec=_config_hooks.build_hook_argument_spec(SPEC),
        supports_check_mode=True,
    )
    params = _as_params(module.params)
    locations = SPEC.locations
    try:
        _agent_config_common.validate_executable(
            module.params["agent_executable"],
            validate=module.params["validate_agent_executable"],
        )
        path = _agent_config_common.resolve_scoped_config_path(
            path=module.params.get("path"),
            scope=module.params["scope"],
            project_dir=module.params.get("project_dir"),
            user_path=locations.user_path,
            project_relative_path=locations.project_relative_path,
            local_relative_path=locations.local_relative_path,
        )
        desired = build_hook_definition(params)
    except (TypeError, ValueError) as exc:
        module.fail_json(msg=str(exc))

    changed, data = _config_hooks.manage_hook_entry(
        module,
        path=path,
        desired=desired,
    )
    entry = _config_hooks.HookEntry(
        changed=changed,
        path=path,
        data=data,
        desired=desired,
    )
    module.exit_json(**_config_hooks.build_hook_result(module, entry))


if __name__ == "__main__":
    main()
