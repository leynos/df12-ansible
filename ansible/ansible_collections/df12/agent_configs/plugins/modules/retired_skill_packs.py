#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Remove retired agent skill packs and report untracked ones.

The repository-pack modules prune what their manifest owns. This module covers
packs installed before that manifest existed. It removes a directory only when
its Git tree ID equals one the caller lists, so an edited or handwritten skill
with the same name is left in place.
"""

from __future__ import annotations

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_retirement,
)

DOCUMENTATION = r"""
---
module: retired_skill_packs
short_description: Remove unchanged copies of retired agent skill packs
version_added: "1.0.0"
description:
  - Removes a directory below a skills root when its name is listed and its Git
    tree ID equals one of the listed trees. As in Git, the only permission that
    counts is whether the owner may execute a file.
  - Leaves symlinks, packs owned by C(.agent-skills-git.json), anything
    changed since publication, anything it cannot read in full and anything
    holding a read-only directory, and reports them.
  - Fails if a verified pack cannot be deleted, after putting what is left back.
  - Checks a pack again after moving it aside, and puts it back if it changed.
  - Reports every skill the manifest does not own, without removing it.
options:
  path:
    description: Skills root of one agent.
    type: path
    required: true
  retired:
    description: Skill packs that their source repository no longer publishes.
    type: list
    elements: dict
    default: []
    suboptions:
      name:
        description: Directory name of the retired pack.
        type: str
        required: true
      trees:
        description:
          - Full Git tree IDs the pack had when published, as printed by
            C(git rev-parse <commit>:skills/<name>).
        type: list
        elements: str
        required: true
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Remove a skill its repository has dropped
  df12.agent_configs.retired_skill_packs:
    path: "{{ ansible_env.HOME }}/.claude/skills"
    retired:
      - name: old-skill
        trees:
          - 0123456789abcdef0123456789abcdef01234567
"""

RETURN = r"""
removed:
  description: Retired packs removed, or that would be removed in check mode.
  returned: always
  type: list
  elements: str
kept:
  description:
    - Listed names left in place, each with a C(reason) of C(managed),
      C(symlink), C(modified), C(unreadable) or C(read-only).
  returned: always
  type: list
  elements: dict
untracked:
  description: Directories holding C(SKILL.md) that no manifest owns.
  returned: always
  type: list
  elements: str
"""


def main() -> None:
    """Run the module.

    Examples
    --------
    Ansible calls this entry point with the module arguments on standard input.
    """
    module = AnsibleModule(
        argument_spec={
            "path": {"type": "path", "required": True},
            "retired": {
                "type": "list",
                "elements": "dict",
                "default": [],
                "options": {
                    "name": {"type": "str", "required": True},
                    "trees": {"type": "list", "elements": "str", "required": True},
                },
            },
        },
        supports_check_mode=True,
    )
    try:
        result = skill_retirement.retire_skill_packs(
            module, module.params["path"], module.params["retired"]
        )
    except (ValueError, OSError) as exc:
        module.fail_json(msg=str(exc))
        return
    module.exit_json(**result)


if __name__ == "__main__":
    main()
