#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Observe installed skill directories and markers in one module invocation.

The caller supplies a matrix of skill groups, each pairing a stable identity
and an absolute root with the skill names expected beneath it. This information
module reports, per target, whether the directory and its ``SKILL.md`` marker
exist as real directories and regular files. It uses ``lstat`` semantics, so a
symlink or dangling link never satisfies either check, and it never reads or
hashes content, takes locks, or alters the filesystem.
"""

from __future__ import annotations

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_layout_matrix,
    skill_layout_request,
)

DOCUMENTATION = r"""
---
module: skill_layout_info
short_description: Observe installed skill directories and SKILL.md markers
version_added: "1.0.0"
description:
  - Observe a caller-owned matrix of skill roots and names in one invocation.
  - Report each skill directory and its C(SKILL.md) marker with C(lstat)
    semantics, so symlinks and dangling links never satisfy directory or
    regular-file checks.
  - Never read or hash file content, take locks, or change the filesystem.
    Content, mode, and provenance checks belong to the Git fixture verifier.
  - Groups and their skill names are observed in input order. Group ids must be
    unique, and skill names must be unique within one group; the same skill name
    or root may appear in different groups and is observed independently.
  - A root is expanded with C(~) and must then be absolute. Its C(..)
    components are preserved rather than collapsed.
  - A symlinked root is reported as a symlink and traversed, because the root
    is an intermediate path component. A symlinked skill directory or marker is
    reported as a symlink and is never treated as the directory or regular file
    it points to.
options:
  groups:
    description:
      - Groups of skill names to observe under one root.
      - Each group is a mapping with exactly C(id), C(root), and C(skills).
      - C(id) is a unique non-empty string.
      - C(root) is expanded with C(~) and must be absolute.
      - C(skills) is a non-empty list of unique skill-directory names validated
        with the shared skill pack-name rule.
    type: list
    elements: raw
    required: true
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Observe the deployed skill layout
  df12.agent_configs.skill_layout_info:
    groups:
      - id: claude-user
        root: "{{ ansible_env.HOME }}/.claude/skills"
        skills: [agent-helper-skill, nextest]
      - id: deepseek-user
        root: "{{ ansible_env.HOME }}/.deepseek/skills"
        skills: [agent-helper-skill, nextest]
  register: skill_layout

- name: Assert every observed skill directory holds a regular marker file
  ansible.builtin.assert:
    that:
      - skill_layout.complete
      - item.directory.state == 'present'
      - item.directory.type == 'directory'
      - item.marker.state == 'present'
      - item.marker.type == 'file'
    fail_msg: >-
      Skill {{ item.root }}/{{ item.name }} was
      {{ item.directory.state }} ({{ item.directory.type }}) with a marker
      that was {{ item.marker.state }} ({{ item.marker.type }})
    quiet: true
  loop: "{{ skill_layout.targets }}"
  loop_control:
    label: "{{ item.group }}:{{ item.name }}"
"""

RETURN = r"""
changed:
  description: Always C(false); the module is read-only in normal and check mode.
  returned: always
  type: bool
groups:
  description:
    - One entry per requested group, in input order.
    - Each entry has C(id), the group's C(root) observation, and C(skills), a
      list of C(name), C(directory), and C(marker) observations.
  returned: always
  type: list
  elements: dict
targets:
  description:
    - Flat observations in group and skill input order.
    - Each entry has C(group), C(group_index), C(index), C(root), C(name),
      C(directory), and C(marker).
    - Every C(directory), C(marker), and root observation has the same fields.
    - C(path) is the observed path and C(state) is C(present), C(absent),
      C(blocked), C(error), or C(unobserved).
    - C(blocked) means a parent path component is not a directory.
      C(unobserved) means a marker was not probed because its skill directory is
      not a real directory.
    - C(type) is C(directory), C(file), C(symlink), or C(other) for a present
      entry, and C(null) otherwise.
    - C(islnk) reports whether the observed entry itself is a symlink, and
      C(link_target) its target.
    - C(reason) explains an C(unobserved) marker. C(errno) and C(message)
      carry an C(error) observation's symbolic error number and diagnostic.
  returned: always
  type: list
  elements: dict
summary:
  description:
    - Counts of C(groups) and C(targets), plus C(root_states),
      C(directory_states), and C(marker_states) mapping each state name to its
      count.
    - C(errors) is the number of observation errors across roots, directories,
      and markers.
  returned: always
  type: dict
complete:
  description:
    - C(false) when any root, directory, or marker observation failed with
      C(error).
    - Absent, blocked, and unobserved entries are observations, not errors.
  returned: always
  type: bool
"""


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(
        argument_spec={
            "groups": {"type": "list", "elements": "raw", "required": True},
        },
        supports_check_mode=True,
    )

    try:
        groups = skill_layout_request.validate_groups(module.params["groups"])
    except skill_layout_request.SkillLayoutRequestError as exc:
        module.fail_json(msg=str(exc))
        return

    try:
        result = skill_layout_matrix.observe_groups(groups)
    except OSError as exc:
        module.fail_json(msg=f"Skill layout observation failed: {exc}")
        return

    module.exit_json(changed=False, **result)


if __name__ == "__main__":
    main()
