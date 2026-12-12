#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Factory Droid skill directories.

The factory_droid_skill.py Ansible module creates, updates, or removes Factory
Droid skills that contain a ``SKILL.md`` file and optional support files. Use
it to provision repeatable user-scoped or project-scoped skills with parameters
such as ``name``, ``scope``, ``project_dir``, ``description``, ``body``,
``user_invocable``, ``disable_model_invocation``, ``metadata``, and
``extra_files``. The module builds front matter, resolves the target skill
directory, and writes the requested Markdown resource from ``main``.

Example playbook task::

    - name: Install a project Factory Droid skill
      df12.agent_configs.factory_droid_skill:
        name: Release helper
        scope: project
        project_dir: /srv/my-repo
        description: Run the release flow and verify artefacts.
        user_invocable: true
        body: |
          Follow docs/release.md and summarise any blockers.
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

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
        ConfigurationMapping,
    )


DOCUMENTATION = r"""
---
module: factory_droid_skill
short_description: Manage Factory Droid skills
version_added: "1.0.0"
description:
  - Manage Factory Droid skill directories containing C(SKILL.md) and optional support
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
  user_invocable:
    description:
      - Optional Factory Droid C(user-invocable) front matter entry.
    type: bool
  disable_model_invocation:
    description:
      - Optional Factory Droid C(disable-model-invocation) front matter entry.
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
- name: Install a project Factory Droid skill
  df12.agent_configs.factory_droid_skill:
    name: Release helper
    scope: project
    project_dir: /srv/my-repo
    description: Run the release flow and verify artefacts.
    user_invocable: true
    body: |
      Follow docs/release.md and summarise any blockers.

- name: Remove a user Factory Droid skill
  df12.agent_configs.factory_droid_skill:
    name: Release helper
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
    user_base="~/.factory/skills",
    project_base=".factory/skills",
)


class FactoryDroidSkillParams(typ.TypedDict):
    """Factory Droid skill parameters read by this module's pure helpers.

    ``name`` is the one value the builders cannot derive, so it is the only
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
    user_invocable: typ.NotRequired[bool | None]
    disable_model_invocation: typ.NotRequired[bool | None]
    metadata: typ.NotRequired[ConfigurationMapping | None]
    extra_files: typ.NotRequired[dict[str, str] | None]


def validate_frontmatter_params(params: FactoryDroidSkillParams) -> None:
    """
    Validate the parameters needed to build skill front matter.

    Parameters
    ----------
    params : FactoryDroidSkillParams
        Skill parameters describing the front matter to build.

    Raises
    ------
    ValueError
        If the state is ``present`` and the description is missing or blank.

    Examples
    --------
    A description is all a present-state skill needs beyond its name::

        validate_frontmatter_params(
            {
                "name": "spec-writer",
                "state": "present",
                "description": "Write a specification",
            }
        )

    An empty description needs one as much as a missing one does::

        validate_frontmatter_params(
            {"name": "spec-writer", "state": "present", "description": ""}
        )
    """
    if _frontmatter_common.needs_description(params):
        msg = "description is required when state=present"
        raise ValueError(msg)


def build_frontmatter(params: FactoryDroidSkillParams) -> ConfigurationMapping:
    """
    Build Factory Droid skill front matter from plain parameters.

    Parameters
    ----------
    params : FactoryDroidSkillParams
        Skill parameters supplying the name, description, optional boolean
        flags, and any extra metadata keys.

    Returns
    -------
    ConfigurationMapping
        Ordered front matter mapping ready to serialise into ``SKILL.md``.
    """
    validate_frontmatter_params(params)
    base: ConfigurationMapping = {
        "name": params["name"],
        "description": params.get("description"),
        "user-invocable": params.get("user_invocable"),
        "disable-model-invocation": params.get("disable_model_invocation"),
    }
    return _agent_config_common.normalize_mapping_order(
        _agent_config_common.merge_dicts(base, params.get("metadata") or {}),
        ["name", "description", "user-invocable", "disable-model-invocation"],
    )


def resolve_directory(params: FactoryDroidSkillParams) -> str:
    """
    Resolve the managed Factory Droid skill directory.

    Parameters
    ----------
    params : FactoryDroidSkillParams
        Skill parameters supplying the ``path``, ``scope``, ``slug``,
        ``name``, and ``project_dir`` values used to construct the target
        path.

    Returns
    -------
    str
        Absolute path to the managed skill directory.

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
    """Run the Ansible module.

    Initialises the ``AnsibleModule``, resolves the target skill
    directory, applies the requested state, and exits via
    ``module.exit_json``.  On parameter errors the module exits early
    via ``module.fail_json``.
    """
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
            "user_invocable": {"type": "bool"},
            "disable_model_invocation": {"type": "bool"},
            "metadata": {"type": "dict", "default": {}},
            "extra_files": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    params = typ.cast("FactoryDroidSkillParams", module.params)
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
