#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Codex CLI skill directories.

The codex_cli_skill.py Ansible module creates, updates, or removes Codex CLI
skills that contain a ``SKILL.md`` file and optional support files such as
``agents/openai.yaml``. Use it to provision repeatable user-scoped or
project-scoped skills with parameters such as ``name``, ``scope``,
``project_dir``, ``description``, ``metadata``, ``body``, ``openai_yaml``,
``openai_yaml_content``, and ``extra_files``. The module exposes helper
functions such as ``build_frontmatter``, ``resolve_directory``, and
``build_extra_files`` to assemble the managed skill directory before
``main`` applies the requested state.

Example playbook task::

    - name: Install a project Codex CLI skill
      df12.agent_configs.codex_cli_skill:
        name: Release helper
        scope: project
        project_dir: /srv/my-repo
        description: Run the release process and verify all checks.
        body: |
          Follow docs/release.md and summarise any blockers.
        openai_yaml:
          interface:
            display_name: Release helper
            short_description: Project release workflow
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    frontmatter_common as _frontmatter_common,
)

DOCUMENTATION = r"""
---
module: codex_cli_skill
short_description: Manage Codex CLI skills
version_added: "1.0.0"
description:
  - Manage Codex CLI skill directories containing C(SKILL.md) and optional support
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
  metadata:
    description:
      - Additional front matter keys.
    type: dict
    default: {}
  openai_yaml:
    description:
      - Structured content for C(agents/openai.yaml).
    type: dict
  openai_yaml_content:
    description:
      - Raw content for C(agents/openai.yaml).
      - Mutually exclusive with C(openai_yaml).
    type: str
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
- name: Install a project Codex skill with interface metadata
  df12.agent_configs.codex_cli_skill:
    name: Release helper
    scope: project
    project_dir: /srv/my-repo
    description: Run the release process and verify all checks.
    body: |
      Follow docs/release.md and summarise any blockers.
    openai_yaml:
      interface:
        display_name: Release helper
        short_description: Project release workflow
      policy:
        allow_implicit_invocation: true

- name: Remove a user Codex skill
  df12.agent_configs.codex_cli_skill:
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
    user_base="~/.agents/skills",
    project_base=".agents/skills",
)


class CodexCliSkillParams(typ.TypedDict):
    """Codex CLI skill parameters read by this module's pure helpers.

    ``name`` is the one value the helpers cannot derive, so it is the only
    required key.  The rest are optional because each helper reads the subset
    it needs and because ``validate_frontmatter_params`` decides at runtime
    which keys a present-state run has to supply.  ``metadata`` and
    ``openai_yaml`` stay open mappings, and ``extra_files`` maps relative paths
    to file contents, because operators choose what those carry.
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
    openai_yaml: typ.NotRequired[_agent_config_common.ConfigurationMapping | None]
    openai_yaml_content: typ.NotRequired[str | None]
    extra_files: typ.NotRequired[dict[str, str] | None]


def validate_frontmatter_params(params: CodexCliSkillParams) -> None:
    """Validate the parameters needed to build skill front matter.

    Parameters
    ----------
    params : CodexCliSkillParams
        Module parameters describing the skill.

    Raises
    ------
    ValueError
        If the state is ``present`` and the description is missing or blank.

    Examples
    --------
    A present-state skill with a description is accepted::

        validate_frontmatter_params(
            {
                "name": "release-notes",
                "state": "present",
                "description": "Draft a changelog",
            }
        )

    A description of spaces alone is refused, because the front matter would
    render nothing for it::

        validate_frontmatter_params(
            {"name": "release-notes", "state": "present", "description": "   "}
        )
    """
    if _frontmatter_common.needs_description(params):
        msg = "description is required when state=present"
        raise ValueError(msg)


def build_frontmatter(
    params: CodexCliSkillParams,
) -> _agent_config_common.ConfigurationMapping:
    """Build Codex CLI skill front matter from plain parameters.

    Parameters
    ----------
    params : CodexCliSkillParams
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


def resolve_directory(params: CodexCliSkillParams) -> str:
    """Resolve the managed Codex skill directory.

    Parameters
    ----------
    params : CodexCliSkillParams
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


def validate_extra_files_params(params: CodexCliSkillParams) -> None:
    """Validate the parameters that describe extra skill files.

    Parameters
    ----------
    params : CodexCliSkillParams
        Module parameters describing the skill.

    Raises
    ------
    ValueError
        If both ``openai_yaml`` and ``openai_yaml_content`` were supplied.

    Notes
    -----
    Supplied means present rather than truthy: ``openai_yaml: {}`` is still an
    operator asking for an ``agents/openai.yaml``, so the mutual exclusion has
    to reject it alongside a non-empty ``openai_yaml_content`` instead of
    silently letting one of the two win.
    """
    if (
        params.get("openai_yaml") is not None
        and params.get("openai_yaml_content") is not None
    ):
        msg = "openai_yaml and openai_yaml_content are mutually exclusive"
        raise ValueError(msg)


def build_extra_files(params: CodexCliSkillParams) -> dict[str, str]:
    """Build the extra files dict, including any OpenAI YAML configuration.

    Parameters
    ----------
    params : CodexCliSkillParams
        Module parameters describing the skill.

    Returns
    -------
    dict[str, str]
        Extra files keyed by their path relative to the skill directory.
    """
    validate_extra_files_params(params)
    openai_yaml = params.get("openai_yaml")
    openai_yaml_content = params.get("openai_yaml_content")
    files = dict(params.get("extra_files") or {})
    if openai_yaml is not None:
        files[str(Path("agents") / ("openai.yaml"))] = (
            _agent_config_common.yaml_dump(openai_yaml) + "\n"
        )
    elif openai_yaml_content is not None:
        files[str(Path("agents") / ("openai.yaml"))] = openai_yaml_content
    return files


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
            "openai_yaml": {"type": "dict"},
            "openai_yaml_content": {"type": "str"},
            "extra_files": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    params = typ.cast("CodexCliSkillParams", module.params)
    try:
        directory = resolve_directory(params)
        frontmatter = build_frontmatter(params)
        extra_files = build_extra_files(params)
    except ValueError as exc:
        module.fail_json(msg=str(exc))

    changes = _agent_config_common.manage_directory_markdown_resource(
        module=module,
        directory=directory,
        primary_filename="SKILL.md",
        frontmatter=frontmatter,
        body=params["body"],
        state=params["state"],
        extra_files=extra_files,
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
