#!/usr/bin/python
"""Manage goose extension (MCP server) definitions in config.yaml.

This module performs read-modify-write updates on ``config.yaml``. Serialise
parallel writes externally, for example by running the play with ``serial: 1``
or looped tasks with ``throttle: 1`` when several tasks can target the same
file.
"""

import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_validators as _validators,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    goose_extension_definition as _goose_extension_definition,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    goose_extension_types as _goose_extension_types,
)

DOCUMENTATION = r"""
---
module: goose_extension
short_description: Manage goose extension (MCP server) definitions
version_added: "1.0.0"
description:
  - Manage goose extensions in C(~/.config/goose/config.yaml) under the C(extensions)
    mapping.
  - goose models Model Context Protocol servers as extensions; this module writes the
    native shape.
options:
  name:
    description:
      - Extension name (the key under C(extensions)).
    type: str
    required: true
  state:
    description:
      - Whether the extension should exist.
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
      - Exact C(config.yaml) path to manage.
      - Overrides C(scope) and C(project_dir).
    type: path
  type:
    description:
      - Extension transport type.
    type: str
    choices: [stdio, streamable_http, builtin]
  cmd:
    description:
      - Executable used for C(stdio) extensions.
    type: str
  args:
    description:
      - Arguments for C(stdio) extensions.
    type: list
    elements: str
    default: []
  envs:
    description:
      - Inline environment variables for C(stdio) and C(streamable_http) extensions.
    type: dict
    default: {}
  env_keys:
    description:
      - Names of environment variables read from the host environment.
    type: list
    elements: str
  uri:
    description:
      - Endpoint URI for C(streamable_http) extensions.
      - Required when O(state=present) and O(type=streamable_http).
    type: str
  headers:
    description:
      - HTTP headers for C(streamable_http) extensions.
      - Keys and values must be strings.
      - Values are sensitive and are redacted from module results.
    type: dict
    default: {}
  enabled:
    description:
      - Whether the extension is enabled.
    type: bool
  bundled:
    description:
      - Whether goose treats the extension as bundled.
    type: bool
  description:
    description:
      - Human-readable extension description.
    type: str
  timeout:
    description:
      - Per-extension start-up timeout in seconds.
    type: int
  available_tools:
    description:
      - Optional allow-list of tool names exposed by the extension.
    type: list
    elements: str
  extra:
    description:
      - Additional raw keys to merge into the extension definition.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Configure a goose stdio extension
  df12.agent_configs.goose_extension:
    name: firecrawl
    type: stdio
    cmd: firecrawl-mcp
    args:
      - --stdio
    envs:
      LOG_LEVEL: info
    timeout: 300

- name: Enable a builtin goose extension
  df12.agent_configs.goose_extension:
    name: developer
    type: builtin
    enabled: true

- name: Configure a goose Streamable HTTP extension
  df12.agent_configs.goose_extension:
    name: deepwiki
    type: streamable_http
    uri: https://mcp.deepwiki.com/mcp
"""

RETURN = r"""
path:
  description: Managed configuration path.
  returned: always
  type: str
extension:
  description:
    - Effective extension definition.
    - HTTP header values are redacted.
  returned: when state == 'present'
  type: dict
"""


# Where this resource lives, and how a failed resolution is reported.
CONFIG_LOCATIONS = _agent_config_common.ScopedConfigLocations(
    user_path="~/.config/goose/config.yaml",
    project_relative_path=str(Path(".goose") / "config.yaml"),
    subject="goose config path",
    addressed_by=("name", "scope"),
)


def _build_desired_extension(
    module: AnsibleModule,
) -> _goose_extension_types.ExtensionDefinition | None:
    """Validate params and build the desired extension; return None for absent.

    Returns
    -------
    ExtensionDefinition | None
        The desired extension mapping, or None when the requested state is
        absent.
    """

    def build() -> _goose_extension_types.ExtensionDefinition:
        """Validate and assemble the extension the present state stores.

        Returns
        -------
        ExtensionDefinition
            The extension definition the present state stores.
        """
        _goose_extension_definition.validate_present_extension_params(module.params)
        extension_params = _goose_extension_types.ExtensionParams(
            name=module.params["name"],
            type=module.params["type"],
            cmd=module.params.get("cmd"),
            args=module.params.get("args") or [],
            envs=module.params.get("envs") or {},
            env_keys=module.params.get("env_keys"),
            uri=module.params.get("uri"),
            headers=module.params.get("headers") or {},
            enabled=module.params.get("enabled"),
            bundled=module.params.get("bundled"),
            description=module.params.get("description"),
            timeout=module.params.get("timeout"),
            available_tools=module.params.get("available_tools"),
            extra=module.params.get("extra") or {},
        )
        return _goose_extension_definition.build_extension_definition(extension_params)

    return _validators.require_present(module, build=build)


def _check_existed_before(module: AnsibleModule, path: str, name: str) -> bool:
    """Return True if an extension named *name* already exists in *path*.

    Returns
    -------
    bool
        Whether the named extension existed before this operation.
    """
    existing_data = _agent_config_common.load_yaml_file(module, path, default={})
    if not isinstance(existing_data, dict):
        return False
    existing = existing_data.get("extensions", {})
    return isinstance(existing, dict) and name in existing


def _assemble_result(
    module: AnsibleModule,
    outcome: _goose_extension_types.ExtensionResult,
) -> dict[str, typ.Any]:
    """Assemble the module result dictionary.

    Returns
    -------
    dict[str, Any]
        The Ansible result mapping, including change state and extension
        details.
    """
    result: dict[str, typ.Any] = {
        "changed": outcome.changed,
        "path": outcome.path,
        "scope": module.params["scope"],
        "name": module.params["name"],
        "state_transition": _agent_config_common._state_transition(
            changed=outcome.changed,
            existed_before=outcome.existed_before,
            state=module.params["state"],
        ),
    }
    if module.params["state"] == "present":
        extension = outcome.data.get("extensions", {}).get(
            module.params["name"], outcome.desired
        )
        if extension is not None:
            result["extension"] = {
                key: (
                    dict.fromkeys(value, "REDACTED")
                    if key == "headers" and value
                    else value
                )
                for key, value in extension.items()
            }
    return result


def _argument_spec() -> _goose_extension_types.ArgumentSpec:
    """Return the module argument specification.

    Returns
    -------
    ArgumentSpec
        The Ansible argument specification for the module.
    """
    return {
        "name": {"type": "str", "required": True},
        "state": {
            "type": "str",
            "choices": ["present", "absent"],
            "default": "present",
        },
        "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
        "project_dir": {"type": "path"},
        "path": {"type": "path"},
        "type": {
            "type": "str",
            "choices": ["stdio", "streamable_http", "builtin"],
        },
        "cmd": {"type": "str"},
        "args": {"type": "list", "elements": "str", "default": []},
        "envs": {"type": "dict", "default": {}},
        "env_keys": {"type": "list", "elements": "str"},
        "uri": {"type": "str"},
        "headers": {
            "type": _goose_extension_definition.validate_headers_argument,
            "default": {},
            "no_log": True,
        },
        "enabled": {"type": "bool"},
        "bundled": {"type": "bool"},
        "description": {"type": "str"},
        "timeout": {"type": "int"},
        "available_tools": {"type": "list", "elements": "str"},
        "extra": {"type": "dict", "default": {}},
    }


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec=_argument_spec(),
        required_if=[
            ["state", "present", ["type"]],
            ["type", "stdio", ["cmd"]],
        ],
        supports_check_mode=True,
    )

    path = _agent_config_common.resolve_scoped_config_or_fail(
        module, locations=CONFIG_LOCATIONS
    )
    desired = _build_desired_extension(module)
    existed_before = _check_existed_before(module, path, module.params["name"])

    changed, data = _agent_config_common.manage_named_yaml_entry(
        module=module,
        path=path,
        root_key="extensions",
        name=module.params["name"],
        # The transport builder returns only native YAML-compatible fields;
        # the recursive mutable alias cannot express TypedDict covariance.
        desired=typ.cast("_agent_config_common.ConfigurationMapping | None", desired),
        state=module.params["state"],
    )

    result = _assemble_result(
        module,
        _goose_extension_types.ExtensionResult(
            changed=changed,
            existed_before=existed_before,
            path=path,
            data=data,
            desired=desired,
        ),
    )
    _agent_config_common.log_operation(
        module,
        "goose_extension",
        action=result["state_transition"],
        path=path,
        name=module.params["name"],
        scope=module.params["scope"],
        state=module.params["state"],
        changed=changed,
    )
    module.exit_json(**result)


if __name__ == "__main__":
    main()
