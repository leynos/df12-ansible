#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Cursor CLI skill directories.

Cursor skills are file-backed instructions that the Cursor agent can discover
from user-scoped ``~/.cursor/skills`` or project-scoped ``.cursor/skills``
directories.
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
module: cursor_cli_skill
short_description: Manage Cursor CLI skills
version_added: "1.0.0"
description:
  - Manage Cursor skill directories containing C(SKILL.md) and optional support files.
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
- name: Install a user Cursor skill
  df12.agent_configs.cursor_cli_skill:
    name: Release helper
    description: Run the release process and verify all checks.
    body: |
      Follow docs/release.md and summarise any blockers.

- name: Remove a project Cursor skill
  df12.agent_configs.cursor_cli_skill:
    name: Release helper
    scope: project
    project_dir: /srv/my-repo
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
    user_base="~/.cursor/skills",
    project_base=".cursor/skills",
)


class CursorCliSkillParams(typ.TypedDict):
    """Cursor CLI skill parameters read by this module's pure helpers.

    ``name`` is the one value the helpers cannot derive, so it is the only
    required key.  The rest are optional because each helper reads the subset
    it needs and because ``validate_frontmatter_params`` decides at runtime
    which keys a present-state run has to supply.  ``metadata`` stays an open
    mapping because operators choose their own front matter keys, and
    ``extra_files`` maps relative paths to file contents.
    """

    name: str
    state: typ.NotRequired[str]
    scope: typ.NotRequired[str]
    slug: typ.NotRequired[str | None]
    path: typ.NotRequired[str | None]
    project_dir: typ.NotRequired[str | None]
    description: typ.NotRequired[str | None]
    body: typ.NotRequired[str]
    metadata: typ.NotRequired[_agent_config_common.ConfigurationMapping | None]
    extra_files: typ.NotRequired[dict[str, str] | None]


def validate_frontmatter_params(params: CursorCliSkillParams) -> None:
    """Validate the parameters needed to build skill front matter.

    Parameters
    ----------
    params : CursorCliSkillParams
        Module parameters describing the skill.

    Raises
    ------
    ValueError
        If the state is ``present`` and the description is missing or blank.

    Examples
    --------
    Present-state parameters carrying a description pass::

        validate_frontmatter_params(
            {
                "name": "diff-review",
                "state": "present",
                "description": "Review a diff",
            }
        )

    Leaving the description out raises ``ValueError`` for the same state::

        validate_frontmatter_params({"name": "diff-review", "state": "present"})
    """
    if _frontmatter_common.needs_description(params):
        msg = "description is required when state=present"
        raise ValueError(msg)


def build_frontmatter(
    params: CursorCliSkillParams,
) -> _agent_config_common.ConfigurationMapping:
    """Build Cursor skill front matter from plain parameters.

    Parameters
    ----------
    params : CursorCliSkillParams
        Module parameters describing the skill.

    Returns
    -------
    ConfigurationMapping
        Managed front matter, ordered with ``name`` and ``description`` first.
    """
    validate_frontmatter_params(params)
    base = {
        "name": params["name"],
        "description": params.get("description"),
    }
    return _agent_config_common.normalize_mapping_order(
        _agent_config_common.merge_dicts(base, params.get("metadata") or {}),
        ["name", "description"],
    )


def resolve_directory(params: CursorCliSkillParams) -> str:
    """Resolve the managed Cursor skill directory.

    Parameters
    ----------
    params : CursorCliSkillParams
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
            "metadata": {"type": "dict", "default": {}},
            "extra_files": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    params = typ.cast("CursorCliSkillParams", module.params)
    try:
        directory = resolve_directory(params)
        frontmatter = build_frontmatter(params)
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

    _agent_config_common.log_operation(
        module,
        "cursor_cli_skill",
        path=directory,
        scope=params["scope"],
        name=params["name"],
        changed=changes.changed,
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
