#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
r"""Manage Claude Code skill directories.

The claude_code_skill.py Ansible module creates, updates, or removes Claude
Code skills that contain a ``SKILL.md`` file and optional support files. Use it
to provision repeatable user-scoped or project-scoped skills with parameters
such as ``name``, ``scope``, ``project_dir``, ``description``,
``allowed_tools``, ``metadata``, ``body``, and ``extra_files``.

Example playbook task::

    - name: Install a project Claude Code skill
      df12.agent_configs.claude_code_skill:
        name: Release checklist
        scope: project
        project_dir: /srv/my-repo
        description: Run the release checklist and verify artefacts.
        allowed_tools:
          - Bash
          - Read
        body: |
          Follow the release checklist in docs/release.md.
"""

from __future__ import annotations

import typing as typ

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    frontmatter_common as _frontmatter_common,
)

DOCUMENTATION = r"""
---
module: claude_code_skill
short_description: Manage Claude Code skills
version_added: "1.0.0"
description:
  - Manage Claude Code skill directories containing C(SKILL.md) and optional support
    files.
options:
  name:
    description:
      - Skill display name.
    type: str
    required: true
  slug:
    description:
      - Directory name for the skill.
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
      - Skill location scope.
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project).
    type: path
  path:
    description:
      - Exact skill directory to manage.
      - Overrides C(scope), C(project_dir), and C(slug).
    type: path
  description:
    description:
      - Skill description used in front matter.
    type: str
  body:
    description:
      - Markdown body for C(SKILL.md).
    type: str
    default: ''
  allowed_tools:
    description:
      - Optional Claude Code C(allowed-tools) front matter entry.
    type: list
    elements: str
  disable_model_invocation:
    description:
      - Optional Claude Code C(disable-model-invocation) front matter entry.
    type: bool
  metadata:
    description:
      - Additional front matter keys.
    type: dict
    default: {}
  extra_files:
    description:
      - Optional extra files written relative to the skill directory.
      - Keys are relative paths and values are file contents.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install a project-scoped Claude skill
  df12.agent_configs.claude_code_skill:
    name: Release checklist
    scope: project
    project_dir: /srv/my-repo
    description: Run the release checklist and verify artefacts.
    allowed_tools:
      - Bash
      - Read
    body: |
      Follow the release checklist in docs/release.md.
    extra_files:
      references/release.md: |
        Keep this skill aligned with the release process.

- name: Remove a user Claude skill
  df12.agent_configs.claude_code_skill:
    name: Release checklist
    scope: user
    state: absent
"""

RETURN = r"""
directory:
  description: Managed skill directory.
  returned: always
  type: str
paths:
  description: Changed paths.
  returned: when changed
  type: list
  elements: str
"""


SKILL_LOCATIONS = _agent_config_common.SlugScopedLocations(
    user_base="~/.claude/skills",
    project_base=".claude/skills",
)


class ClaudeCodeSkillParams(typ.TypedDict):
    """Claude Code skill parameters read by this module's pure helpers.

    ``name`` is the one value the helpers cannot derive, so it is the only
    required key.  The rest are optional because each helper reads the subset
    it needs and because ``validate_frontmatter_params`` decides at runtime
    which keys a present-state run has to supply.  ``metadata`` and
    ``extra_files`` stay open mappings: operators choose their own keys.
    """

    name: str
    state: typ.NotRequired[str]
    scope: typ.NotRequired[str]
    slug: typ.NotRequired[str | None]
    path: typ.NotRequired[str | None]
    project_dir: typ.NotRequired[str | None]
    description: typ.NotRequired[str | None]
    body: typ.NotRequired[str]
    allowed_tools: typ.NotRequired[list[_agent_config_common.ConfigurationValue] | None]
    disable_model_invocation: typ.NotRequired[bool | None]
    metadata: typ.NotRequired[_agent_config_common.ConfigurationMapping | None]
    extra_files: typ.NotRequired[dict[str, str] | None]


def resolve_directory(params: ClaudeCodeSkillParams) -> str:
    """Resolve the managed Claude skill directory.

    Parameters
    ----------
    params : ClaudeCodeSkillParams
        Module parameters describing the skill.

    Returns
    -------
    str
        Directory that holds the managed skill.

    Notes
    -----
    Path resolution failures surface as ``ValueError`` from
    ``resolve_scoped_config_path``; ``main()`` translates them into a failed
    module result.
    """
    return _agent_config_common.resolve_slug_scoped_path(
        params,
        locations=SKILL_LOCATIONS,
        slugify=_agent_config_common.slugify,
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
            "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
            "project_dir": {"type": "path"},
            "path": {"type": "path"},
            "description": {"type": "str"},
            "body": {"type": "str", "default": ""},
            "allowed_tools": {"type": "list", "elements": "str"},
            "disable_model_invocation": {"type": "bool"},
            "metadata": {"type": "dict", "default": {}},
            "extra_files": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    params = typ.cast("ClaudeCodeSkillParams", module.params)
    try:
        directory = resolve_directory(params)
        frontmatter = _frontmatter_common.build_claude_code_frontmatter(params)
    except ValueError as exc:
        module.fail_json(msg=str(exc))

    changes = _agent_config_common.manage_directory_markdown_resource(
        module=module,
        directory=directory,
        primary_filename="SKILL.md",
        frontmatter=frontmatter,
        body=params["body"],
        state=params["state"],
        extra_files=params.get("extra_files") or {},
    )

    module.exit_json(
        changed=changes.changed,
        directory=directory,
        paths=changes.paths,
        scope=params["scope"],
        slug=params.get("slug") or _agent_config_common.slugify(params["name"]),
        name=params["name"],
    )


if __name__ == "__main__":
    main()
