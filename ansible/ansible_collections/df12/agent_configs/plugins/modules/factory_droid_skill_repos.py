#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage repository-sourced Factory Droid skill packs.

This adapter delegates repository validation, shared caching, pack discovery,
ownership tracking, and publication to ``skill_repository_module``. A source
repository must have exactly one root-level ``skills/`` or ``skill/`` directory;
each selected child pack includes its ``SKILL.md`` and supporting files. Packs
are published to ``~/.factory/skills`` for user scope or ``.factory/skills`` for project
scope, using the shared managed-user cache at
``~/.cache/agent-skills-git``.

This repository-list API is separate from ``factory_droid_skill``, which manages an
individual skill from supplied content. Both APIs remain available. A repository
convergence restores individual edits to repository-managed packs; choose
distinct pack names when combining the APIs.
"""

from __future__ import annotations

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repository_module,
)

DOCUMENTATION = r"""
---
module: factory_droid_skill_repos
short_description: Manage Factory Droid skill packs from Git repositories
version_added: "1.0.0"
description:
  - Use C(~/.factory/skills) for user scope or C(.factory/skills) below the project
    directory.
extends_documentation_fragment:
  - df12.agent_configs.skill_repos
options:
  owner:
    description:
      - Manifest owner identifier. Identical content can have multiple owners at shared
        destinations.
    type: str
    default: factory_droid
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install all packs from a Git repository
  df12.agent_configs.factory_droid_skill_repos:
    repositories:
      - https://github.com/leynos/rust-skill.git
    cache_max_age: 300

- name: Install the browser pack paired with a required runtime release
  df12.agent_configs.factory_droid_skill_repos:
    repositories:
      - url: https://github.com/vercel-labs/agent-browser.git
        version: v0.34.0
        include: [agent-browser]
        refresh: missing

- name: Release this agent's repository pack ownership
  df12.agent_configs.factory_droid_skill_repos:
    repositories: []
    state: absent
"""

RETURN = r"""
changed:
  description: Whether cache objects, managed packs, or ownership would change.
  returned: always
  type: bool
directory:
  description: Resolved native skills root.
  returned: always
  type: str
repositories:
  description: >-
    Redacted source identity, slug, cache path, version, commit, and fetch evidence.
  returned: always
  type: list
  elements: dict
packs:
  description: >-
    Pack names, repository identities, and created, updated, unchanged, or pending
    states.
  returned: always
  type: list
  elements: dict
removed:
  description: Pack names pruned after their final owner releases them.
  returned: always
  type: list
  elements: str
ignored:
  description: Source children that are not selected skill packs.
  returned: always
  type: list
  elements: str
owner:
  description: Effective manifest owner identifier.
  returned: always
  type: str
scope:
  description: Requested destination scope.
  returned: always
  type: str
state:
  description: Requested ownership state.
  returned: always
  type: str
"""


def main() -> None:
    """Run the Ansible repository-pack module for Factory Droid."""
    module = AnsibleModule(
        argument_spec=skill_repository_module.argument_spec("factory_droid"),
        supports_check_mode=True,
    )
    skill_repository_module.execute(
        module, user_root="~/.factory/skills", project_root=".factory/skills"
    )


if __name__ == "__main__":
    main()
