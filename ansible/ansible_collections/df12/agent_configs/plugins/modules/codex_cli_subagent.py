#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Codex CLI subagent files and their config.toml registry entries.

This module creates or removes a subagent TOML file under ``~/.codex/agents``
and keeps the corresponding ``[agents.<slug>]`` entry in the Codex
``config.toml`` registry in sync. When a registry write fails after the
subagent file has already changed, the module restores both file snapshots so
the two surfaces are never left partially updated.
"""

from __future__ import annotations

from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    codex_ops as _codex_subagent_helpers,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.codex_ops import (
    RegistryModuleProxy as RegistryModuleProxy,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.codex_ops import (
    RegistryWriteError as RegistryWriteError,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.codex_ops import (
    validate_subagent_definition_params as validate_subagent_definition_params,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.file_backup import (
    restore_snapshot as restore_snapshot,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.file_backup import (
    snapshot_path as snapshot_path,
)

# Public re-exports preserved for the existing test suite. The helpers
# live in ``module_utils`` so the module file fits df12's 400-line cap.

# Preserve the existing helper facade for Python callers.

__all__ = (
    "RegistryModuleProxy",
    "RegistryWriteError",
    "main",
    "restore_snapshot",
    "snapshot_path",
    "validate_subagent_definition_params",
)

DOCUMENTATION = r"""
---
module: codex_cli_subagent
short_description: Manage Codex CLI custom subagents
version_added: "1.0.0"
description:
  - Manage Codex CLI custom subagent TOML files in C(~/.codex/agents/) or
    C(.codex/agents/).
  - Register the subagent in the matching Codex C(config.toml) C([agents]) table so
    Codex can load it.
options:
  name:
    description:
      - Subagent name.
    type: str
    required: true
  slug:
    description:
      - File name without the C(.toml) suffix.
      - Defaults to a slug derived from C(name).
    type: str
  state:
    description:
      - Whether the subagent should exist.
    type: str
    choices: [present, absent]
    default: present
  scope:
    description:
      - Subagent location scope.
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project).
    type: path
  path:
    description:
      - Exact subagent TOML file to manage.
      - Overrides C(scope), C(project_dir), and C(slug).
    type: path
  config_path:
    description:
      - Exact Codex C(config.toml) path used for the subagent registry entry.
      - Overrides the path inferred from C(scope) and C(project_dir).
    type: path
  config_file:
    description:
      - C(config_file) value to write under C([agents.<slug>]).
      - Defaults to the subagent TOML path relative to the Codex configuration directory
        when possible.
    type: str
  description:
    description:
      - Human-readable subagent description.
    type: str
  developer_instructions:
    description:
      - Developer instructions for the subagent.
    type: str
  nickname_candidates:
    description:
      - Optional nickname candidates.
    type: list
    elements: str
  model:
    description:
      - Optional model identifier.
    type: str
  model_reasoning_effort:
    description:
      - Optional reasoning effort setting.
    type: str
  sandbox_mode:
    description:
      - Optional sandbox mode.
    type: str
  mcp_servers:
    description:
      - Optional list of MCP servers exposed to the subagent.
      - Rendered into Codex's map-shaped C(mcp_servers) config table with concrete
        per-server definitions.
      - Names must be explicitly supported by the module; currently C(context_pack) is
        supported.
    type: list
    elements: str
  extra:
    description:
      - Additional raw keys to merge into the TOML document.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Create a project Codex reviewer subagent
  df12.agent_configs.codex_cli_subagent:
    name: Reviewer
    scope: project
    project_dir: /srv/my-repo
    description: Review changes and highlight correctness risks.
    developer_instructions: |
      Review diffs carefully and prioritise concrete defects.
    nickname_candidates:
      - reviewer
      - review
    model: gpt-5
    sandbox_mode: workspace-write
    mcp_servers:
      - context_pack

- name: Remove a user Codex subagent
  df12.agent_configs.codex_cli_subagent:
    name: Reviewer
    scope: user
    state: absent
"""

RETURN = r"""
path:
  description: Managed subagent file path.
  returned: always
  type: str
config_path:
  description: Managed Codex config path.
  returned: always
  type: str
subagent:
  description: Effective TOML content.
  returned: when state == 'present'
  type: dict
registry:
  description: Effective Codex C([agents.<slug>]) registry entry.
  returned: when state == 'present'
  type: dict
"""


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str", "required": True},
            "slug": {"type": "str"},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
            "project_dir": {"type": "path"},
            "path": {"type": "path"},
            "config_path": {"type": "path"},
            "config_file": {"type": "str"},
            "description": {"type": "str"},
            "developer_instructions": {"type": "str"},
            "nickname_candidates": {"type": "list", "elements": "str"},
            "model": {"type": "str"},
            "model_reasoning_effort": {"type": "str"},
            "sandbox_mode": {"type": "str"},
            "mcp_servers": {"type": "list", "elements": "str"},
            "extra": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    params = module.params
    try:
        path = _codex_subagent_helpers.resolve_subagent_path(params)
        ctx = _codex_subagent_helpers.SubagentContext(
            path=path,
            config_path=_codex_subagent_helpers.resolve_config_path(params),
            slug=params.get("slug") or _agent_config_common.slugify(Path(path).stem),
        )
        if params["state"] == "present":
            config_file = params.get(
                "config_file"
            ) or _agent_config_common.resolve_relative_config_file(
                ctx.path, ctx.config_path
            )
            documents = _codex_subagent_helpers.SubagentDocuments(
                subagent=_codex_subagent_helpers.build_validated_subagent_definition(
                    params
                ),
                registry=_codex_subagent_helpers.build_registry_definition(
                    params, config_file
                ),
            )
    except ValueError as exc:
        module.fail_json(msg=str(exc))

    registry_module = _codex_subagent_helpers.RegistryModuleProxy(module)
    if params["state"] == "absent":
        _codex_subagent_helpers.handle_absent(module, registry_module, ctx)
    else:
        _codex_subagent_helpers.handle_present(module, registry_module, ctx, documents)


if __name__ == "__main__":
    main()
