#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Claude Code custom subagent Markdown files.

This Ansible module creates, updates, or removes Claude Code subagent files
in user or project scopes. Each subagent is a single Markdown file with a
YAML front-matter header that declares ``name``, ``description``, an
optional ``model``, and an optional ``tools`` list. When ``tools`` is
explicit, MCP server wildcards are derived from ``extra_frontmatter``'s
``mcpServers`` declarations. The body below the front matter is the
subagent's system prompt.

The module is the Claude Code counterpart to ``codex_cli_subagent`` and is
consumed by the ``agent_tools`` role's data-driven subagent manifest,
which lives at ``agents/subagents.yml`` in the public agent-helper-scripts
repository and is loaded from its checkout at runtime. Provider-agnostic
scaffolding (identifier validation, path resolution, file-operation
logging) lives in :mod:`...module_utils.subagents`.

Example playbook task::

    - name: Install a project Claude Code subagent
      df12.agent_configs.claude_code_subagent:
        name: code-reviewer
        scope: project
        project_dir: /srv/my-repo
        description: Review code for correctness, security, and missing tests.
        model: sonnet
        tools:
          - Read
          - Grep
          - Glob
        prompt: |
          You are code-reviewer.
"""

from __future__ import annotations

import dataclasses

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    claude_dom as _claude_subagent_config,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    subagents as _subagent_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    _IDENTIFIER_DESCRIPTION as _IDENTIFIER_DESCRIPTION,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    _IDENTIFIER_PATTERN as _IDENTIFIER_PATTERN,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    _PROJECT_AGENT_SEGMENTS as _PROJECT_AGENT_SEGMENTS,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    _USER_AGENT_DIR as _USER_AGENT_DIR,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    MANAGED_FRONTMATTER_KEYS as MANAGED_FRONTMATTER_KEYS,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    SCOPE_CONFIG as SCOPE_CONFIG,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    build_frontmatter as build_frontmatter,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    resolve_path as resolve_path,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    validate_identifiers as validate_identifiers,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.claude_dom import (
    validate_subagent_params as validate_subagent_params,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.subagents import (
    resolved_scope as resolved_scope,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.subagents import (
    resolved_slug as resolved_slug,
)

DOCUMENTATION = r"""
---
module: claude_code_subagent
short_description: Manage Claude Code custom subagents
version_added: "1.0.0"
description:
  - Manage Claude Code custom subagent files in C(~/.claude/agents/) (user scope) or
    C(.claude/agents/) (project scope).
  - Each subagent is a Markdown file whose YAML front matter declares C(name),
    C(description), optional C(model), and optional C(tools).
  - The body below the front matter is the subagent's system prompt.
options:
  name:
    description:
      - Subagent name as it appears in the YAML front matter.
      - Must use lowercase letters and hyphens per the Claude Code subagent
        specification.
    type: str
    required: true
  slug:
    description:
      - File name without the C(.md) suffix.
      - Defaults to a slug derived from C(name).
    type: str
  state:
    description:
      - Whether the managed resource should exist.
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
      - Exact subagent Markdown file to manage.
      - Overrides C(scope), C(project_dir), and C(slug).
    type: path
  description:
    description:
      - Subagent description used in front matter and shown by C(/agents).
    type: str
  prompt:
    description:
      - Markdown body for the subagent file (its system prompt).
    type: str
    default: ''
  model:
    description:
      - Optional Claude Code model identifier (for example C(sonnet), C(opus),
        C(haiku)).
    type: str
  tools:
    description:
      - Optional Claude Code C(tools) front matter entry.
      - When omitted, the subagent inherits the parent session's tool set.
      - When explicitly set, including as an empty list, one C(mcp__<server>__*)
        entry is appended for each server in C(extra_frontmatter.mcpServers)
        whose exact wildcard is not already present.
      - A server name comes from a string list entry or an inline mapping key.
        Derived entries follow the supplied entries in declaration order.
    type: list
    elements: str
  extra_frontmatter:
    description:
      - Additional front matter keys.
      - Must not override the managed keys C(name), C(description), C(model), or
        C(tools).
      - When C(tools) is set, C(mcpServers) must be a list of non-empty server
        names without surrounding whitespace or non-empty inline mappings with
        non-empty string keys without surrounding whitespace.
    type: dict
    default: {}
notes:
  - >-
    This module performs non-atomic read-modify-write operations on the
    subagent Markdown file. Serialise concurrent invocations with
    C(serial: 1) in the play or task ordering when multiple tasks can
    target the same subagent file or its parent C(.claude/agents)
    directory.
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install a user-scoped Claude Code reconnaissance subagent
  df12.agent_configs.claude_code_subagent:
    name: wyvern
    scope: user
    description: Fast reconnaissance sub-agent for read-heavy exploration.
    model: sonnet
    tools:
      - Read
      - Grep
      - Glob
    prompt: |
      You are wyvern, a fast reconnaissance agent.

- name: Install a project-scoped Claude Code subagent
  df12.agent_configs.claude_code_subagent:
    name: code-reviewer
    scope: project
    project_dir: /srv/my-repo
    description: Review the diff for risks and missing tests.
    tools:
      - Read
      - Grep
    prompt: |
      Review the diff against main.

- name: Install a Claude Code subagent with MCP server tool grants
  df12.agent_configs.claude_code_subagent:
    name: research-assistant
    scope: user
    description: Researches the codebase and its external dependencies.
    tools:
      - Read
      - Grep
    extra_frontmatter:
      mcpServers:
        - context_pack
        - codegraph:
            command: codegraph-mcp
    prompt: |
      Research the task and return concise findings.

- name: Remove a user Claude Code subagent
  df12.agent_configs.claude_code_subagent:
    name: wyvern
    scope: user
    state: absent
"""

RETURN = r"""
path:
  description: Managed subagent file path.
  returned: always
  type: str
scope:
  description: Resolved subagent scope.
  returned: always
  type: str
slug:
  description: Resolved subagent slug (file name without C(.md)).
  returned: always
  type: str
name:
  description: Subagent name as recorded in YAML front matter.
  returned: always
  type: str
"""


MODULE_NAME = "claude_code_subagent"

# Re-exports keep the module-level names that existing tests assert against
# (``claude_code_subagent._IDENTIFIER_PATTERN``,
# ``claude_code_subagent.MANAGED_FRONTMATTER_KEYS``, etc.) working after the
# pure helpers moved into ``module_utils.claude_subagent_config``.

# Preserve the existing helper facade for Python callers.

__all__ = (
    "MANAGED_FRONTMATTER_KEYS",
    "MODULE_NAME",
    "SCOPE_CONFIG",
    "_IDENTIFIER_DESCRIPTION",
    "_IDENTIFIER_PATTERN",
    "_PROJECT_AGENT_SEGMENTS",
    "_USER_AGENT_DIR",
    "build_frontmatter",
    "main",
    "resolve_path",
    "resolved_scope",
    "resolved_slug",
    "validate_identifiers",
    "validate_subagent_params",
)


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str", "required": True},
            "slug": {"type": "str"},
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
            "description": {"type": "str"},
            "prompt": {"type": "str", "default": ""},
            "model": {"type": "str"},
            "tools": {"type": "list", "elements": "str"},
            "extra_frontmatter": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    state: str = module.params["state"]
    name: str = module.params["name"]
    scope: str = module.params["scope"]

    base_ctx = _subagent_common.SubagentOperationContext(
        module_name=MODULE_NAME, name=name, state=state, scope=scope
    )
    _subagent_common.run_identifier_validation(
        module, base_ctx, _claude_subagent_config.validate_identifiers
    )
    path = _subagent_common.run_path_resolution(
        module, base_ctx, _claude_subagent_config.resolve_path
    )
    ctx = dataclasses.replace(base_ctx, path=path)

    frontmatter = (
        _subagent_common.run_present_frontmatter_build(
            module, ctx, _claude_subagent_config.build_frontmatter
        )
        if state == "present"
        else {}
    )
    changed = _subagent_common.run_markdown_file_operation(
        module, ctx, frontmatter, module.params["prompt"]
    )

    module.exit_json(
        changed=changed,
        path=path,
        scope=_subagent_common.resolved_scope(
            path, module.params.get("path"), scope, _claude_subagent_config.SCOPE_CONFIG
        ),
        slug=_subagent_common.resolved_slug(
            path, module.params.get("slug"), name, _agent_config_common.slugify
        ),
        name=name,
    )


if __name__ == "__main__":
    main()
