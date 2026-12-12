#!/usr/bin/python
"""Manage goose skill directories.

goose discovers skills as ``SKILL.md`` bundles under ``~/.agents/skills/<slug>/``
(it also reads the legacy ``~/.claude/skills`` location). This module renders a
skill bundle idempotently, mirroring the DeepSeek-TUI skill module.

This module performs read-modify-write updates across a skill directory.
Serialise parallel writes externally, for example by running the play with
``serial: 1`` when several hosts or tasks can target the same directory.
"""

from __future__ import annotations

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_resources as _skill_resources,
)

DOCUMENTATION = r"""
---
module: goose_skill
short_description: Manage goose skills
version_added: "1.0.0"
description:
  - Manage goose skill directories containing C(SKILL.md) and optional support files.
  - Skills are written under C(~/.agents/skills/<slug>/), goose's shared skills
    location.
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
      - C(project) writes to C(.agents/skills/<slug>) within the project.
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
      - Required when C(state=present).
    type: str
  body:
    description:
      - Markdown body for C(SKILL.md).
    type: str
    default: ''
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
- name: Install a user goose skill
  df12.agent_configs.goose_skill:
    name: Release helper
    description: Run the release flow and verify artefacts.
    body: |
      Follow docs/release.md and summarise any blockers.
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


SKILL = _skill_resources.SkillModuleSpec(
    locations=_agent_config_common.SlugScopedLocations(
        user_base="~/.agents/skills",
        project_base=".agents/skills",
    ),
    managed_fields={
        "name": "name",
        "description": "description",
    },
    protected_keys=("name", "description"),
    required_if=[["state", "present", ["description"]]],
    resolution_label="goose skill",
    operation="goose_skill",
    report_state_transition=True,
)


def main() -> None:
    """Run the Ansible module."""
    _skill_resources.run_skill_module(SKILL)


if __name__ == "__main__":
    main()
