#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Codex CLI command hook configuration.

This Ansible module creates, updates, or removes Codex CLI command hooks in
user-scoped ``~/.codex/hooks.json`` files or project-scoped
``.codex/hooks.json`` files. It is useful for provisioning repeatable Codex
automation such as session start hooks, stop hooks, or tool-use checks, and it
also enables the matching Codex hooks feature flag in ``config.toml`` when
hooks are present. Common inputs include ``agent_executable``, ``scope``,
``project_dir``, ``event``, ``matcher``, ``command``, ``timeout``,
``status_message``, ``async_hook``, and ``extra``.

Example playbook task::

    - name: Install a project Codex Stop hook
      df12.agent_configs.codex_cli_hook:
        agent_executable: /home/alice/.local/bin/codex
        scope: project
        project_dir: /srv/my-repo
        event: Stop
        command: /srv/my-repo/.codex/hooks/stop.sh
        timeout: 30

The whole read-modify-write cycle holds an exclusive advisory lock on the
sibling ``<name>.lock`` file, so cooperative processes on the same host take
turns instead of losing each other's updates. The lock survives the atomic
replacement write, but it does not protect files shared over NFS, or writers
that ignore it.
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
from ansible_collections.df12.agent_configs.plugins.module_utils.codex_types import (
    CodexCliHookParams as CodexCliHookParams,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
        ConfigurationMapping,
        TomlMapping,
    )

__all__ = ["CodexCliHookParams"]

DOCUMENTATION = r"""
---
module: codex_cli_hook
short_description: Manage Codex CLI command hooks
version_added: "1.0.0"
description:
  - Manage Codex CLI command hooks in C(~/.codex/hooks.json) or C(.codex/hooks.json).
  - When creating hooks, the module also ensures C([features] hooks = true) in the
    corresponding Codex C(config.toml).
  - This module currently manages command hooks and requires an explicit Codex
    executable path.
options:
  agent_executable:
    description:
      - Path to the Codex CLI executable associated with this hook configuration.
      - The current implementation stores and optionally validates this path, but edits
        the configuration files directly.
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
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project).
    type: path
  path:
    description:
      - Exact C(hooks.json) path to manage.
      - Overrides C(scope) and C(project_dir).
    type: path
  config_path:
    description:
      - Exact C(config.toml) path used for the Codex feature flag.
      - Overrides the path inferred from C(scope) and C(project_dir).
    type: path
  event:
    description:
      - Codex hook event name.
    type: str
    required: true
  matcher:
    description:
      - Optional matcher for the event.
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
  status_message:
    description:
      - Optional status message displayed by Codex while the hook runs.
    type: str
  async_hook:
    description:
      - Whether Codex should treat the command hook as asynchronous.
      - Codex currently skips asynchronous command hooks, so leave this disabled for
        blocking quality gates.
    type: bool
    default: false
  extra:
    description:
      - Additional raw keys to merge into the hook definition.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Add a Codex PostToolUse hook
  df12.agent_configs.codex_cli_hook:
    agent_executable: /home/alice/.local/bin/codex
    scope: project
    project_dir: /srv/my-repo
    event: PostToolUse
    matcher: Bash
    command: /srv/my-repo/.codex/hooks/post-bash.sh
    status_message: Running repository checks

- name: Add a Codex SessionStart hook
  df12.agent_configs.codex_cli_hook:
    agent_executable: /home/alice/.local/bin/codex
    scope: user
    event: SessionStart
    command: /home/alice/.codex/hooks/session-start.sh
    timeout: 30

- name: Remove a Codex hook
  df12.agent_configs.codex_cli_hook:
    agent_executable: /home/alice/.local/bin/codex
    scope: user
    event: Stop
    command: /usr/local/bin/notify-codex-stop
    state: absent
"""

RETURN = r"""
path:
  description: Managed hooks.json path.
  returned: always
  type: str
config_path:
  description: Managed config.toml path used for the feature flag.
  returned: always
  type: str
hook:
  description: Effective hook entry.
  returned: when state == 'present'
  type: dict
"""

ARGUMENT_SPEC: dict = {
    "agent_executable": {"type": "path", "required": True},
    "validate_agent_executable": {"type": "bool", "default": False},
    "state": {
        "type": "str",
        "choices": ["present", "absent"],
        "default": "present",
    },
    "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
    "project_dir": {"type": "path"},
    "path": {"type": "path"},
    "config_path": {"type": "path"},
    "event": {"type": "str", "required": True},
    "matcher": {"type": "str"},
    "command": {"type": "str", "required": True},
    "timeout": {"type": "int"},
    "status_message": {"type": "str"},
    "async_hook": {"type": "bool", "default": False},
    "extra": {"type": "dict", "default": {}},
}


def build_hook_definition(params: CodexCliHookParams) -> ConfigurationMapping:
    """Build a Codex CLI hook definition from plain parameters.

    Parameters
    ----------
    params : CodexCliHookParams
        Module parameters describing the hook.

    Returns
    -------
    ConfigurationMapping
        Effective hook definition with ``None`` values removed.
    """
    desired: ConfigurationMapping = {
        "type": "command",
        "command": params["command"],
        "timeout": params.get("timeout"),
        "async": params.get("async_hook"),
        "statusMessage": params.get("status_message"),
    }
    desired.update(params.get("extra") or {})
    return _agent_config_common.clean_dict(desired)


def validate_hook_config_shape(data: object, config_path: str) -> TomlMapping:
    """Return the ``[features]`` table of a parsed Codex config file.

    Parameters
    ----------
    data : object
        Parsed TOML document loaded from ``config_path``.
    config_path : str
        Path the document was loaded from, quoted in error messages.

    Returns
    -------
    TomlMapping
        The document's ``[features]`` table, or a new empty table when the
        document has none.  ``data`` is not modified, so a caller that has to
        persist an empty table attaches the returned object itself.

    Raises
    ------
    TypeError
        If the TOML root is not a table, or if ``[features]`` is not a table.
    """
    if not isinstance(data, dict):
        msg = f"Expected TOML root object in {config_path}"
        raise TypeError(msg)
    features = data.get("features", {})
    if not isinstance(features, dict):
        msg = f"Expected [features] to be a table in {config_path}"
        raise TypeError(msg)
    return typ.cast("TomlMapping", features)


def ensure_feature_flag(module: AnsibleModule, config_path: str) -> bool:
    """Enable the hooks feature flag in the Codex config file.

    Parameters
    ----------
    module : AnsibleModule
        The Ansible module instance, used for check mode and file logging.
    config_path : str
        Path to the Codex ``config.toml`` file.

    Returns
    -------
    bool
        ``True`` when the configuration needs to change, ``False`` when the
        flag is already correct.

    Notes
    -----
    A malformed configuration surfaces as ``TypeError`` from
    ``validate_hook_config_shape``; ``main()`` translates it into a failed
    module result.
    """
    with _agent_config_common.module_file_lock(module, config_path):
        data, removed_legacy_block = _agent_config_common.load_toml_file(
            module, config_path
        )
        features = validate_hook_config_shape(data, config_path)
        removed_legacy_flag = "codex_hooks" in features
        features.pop("codex_hooks", None)
        already_correct = features.get("hooks") is True
        needs_cleanup = removed_legacy_block or removed_legacy_flag
        if already_correct and not needs_cleanup:
            return False
        features["hooks"] = True
        # ``features`` is already the document's own table when the key is
        # present, so the mutation above has landed. Re-assigning it would
        # route through TOMLKit's replacement path, which re-copies trivia onto
        # the table; on tomlkit 0.13.2 that emits a stray blank line before the
        # following table. Attach only a detached table, so the render does not
        # depend on which tomlkit version resolves.
        if "features" not in data:
            data["features"] = features
        if module.check_mode:
            return True
        _agent_config_common.write_toml_if_changed(module, config_path, data)
        return True


def _resolve_hook_paths(params: CodexCliHookParams) -> tuple[str, str]:
    """Resolve the hooks.json and config.toml paths from plain parameters.

    Parameters
    ----------
    params : CodexCliHookParams
        Module parameters describing the hook.

    Returns
    -------
    tuple[str, str]
        The resolved ``hooks.json`` and ``config.toml`` paths.

    Notes
    -----
    Path resolution failures surface as ``ValueError`` from
    ``resolve_scoped_config_path``; ``main()`` translates them into a failed
    module result.
    """
    hooks_path = _agent_config_common.resolve_scoped_config_path(
        path=params.get("path"),
        scope=params.get("scope", "user"),
        project_dir=params.get("project_dir"),
        user_path="~/.codex/hooks.json",
        project_relative_path=str(Path(".codex") / ("hooks.json")),
    )
    config_path = _agent_config_common.resolve_scoped_config_path(
        path=params.get("config_path"),
        scope=params.get("scope", "user"),
        project_dir=params.get("project_dir"),
        user_path="~/.codex/config.toml",
        project_relative_path=str(Path(".codex") / ("config.toml")),
    )
    return hooks_path, config_path


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec=ARGUMENT_SPEC,
        supports_check_mode=True,
    )

    params = typ.cast("CodexCliHookParams", module.params)
    try:
        _agent_config_common.validate_executable(
            module.params["agent_executable"],
            validate=module.params["validate_agent_executable"],
        )
        hooks_path, config_path = _resolve_hook_paths(params)
    except ValueError as exc:
        module.fail_json(msg=str(exc))

    desired = build_hook_definition(params)
    changed_hook, data = _config_hooks.manage_hook_entry(
        module,
        path=hooks_path,
        desired=desired,
    )

    changed_flag = False
    if module.params["state"] == "present":
        try:
            changed_flag = ensure_feature_flag(module, config_path)
        except (TypeError, ValueError) as exc:
            module.fail_json(msg=str(exc))

    result = _config_hooks.build_hook_result(
        module,
        _config_hooks.HookEntry(
            changed=changed_hook or changed_flag,
            path=hooks_path,
            data=data,
            desired=desired,
            reports_absent_hook=True,
            extra={
                "config_path": config_path,
                "feature_flag_set": module.params["state"] == "present",
            },
        ),
    )
    module.exit_json(**result)


if __name__ == "__main__":
    main()
