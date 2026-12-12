#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Factory Droid custom droid Markdown files.

The factory_droid_droid.py Ansible module creates, updates, or removes custom
Factory Droid droids in user-scoped ``~/.factory/droids`` directories or
project-scoped ``.factory/droids`` directories. Use it to provision repeatable
droid prompts with front matter such as ``name``, ``description``, ``model``,
``reasoning_effort``, ``tools``, and additional ``metadata``. The module builds
front matter with ``build_frontmatter``, resolves the managed file path with
``resolve_path``, and writes the requested Markdown body from ``main``.

Example playbook task::

    - name: Create a project Factory Droid reviewer
      df12.agent_configs.factory_droid_droid:
        name: Reviewer
        scope: project
        project_dir: /srv/my-repo
        description: Review changes and identify concrete risks.
        model: inherit
        reasoning_effort: high
        tools:
          - Read
          - Edit
          - Execute
        body: |
          Review the supplied changes and highlight correctness issues.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    markdown_command as _markdown_command,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
        ConfigurationMapping,
        ConfigurationValue,
    )

DOCUMENTATION = r"""
---
module: factory_droid_droid
short_description: Manage Factory Droid custom droids
version_added: "1.0.0"
description:
  - Manage Factory Droid custom droid Markdown files in C(~/.factory/droids/) or
    C(.factory/droids/).
options:
  name:
    description:
      - Droid name.
    type: str
    required: true
  slug:
    description:
      - File name without the C(.md) suffix.
      - Defaults to a slug derived from C(name).
      - Must contain only letters, numbers, dots, underscores, or hyphens, cannot start
        with punctuation, and cannot end with a dot.
    type: str
  state:
    description:
      - Whether the droid should exist.
    type: str
    choices: [present, absent]
    default: present
  scope:
    description:
      - Droid location scope.
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project).
    type: path
  path:
    description:
      - Exact droid Markdown file to manage.
      - Overrides C(scope), C(project_dir), and C(slug).
    type: path
  description:
    description:
      - Optional droid description.
    type: str
  body:
    description:
      - Markdown body for the droid prompt.
    type: str
    default: ''
  model:
    description:
      - Optional model identifier, or C(inherit).
    type: str
  reasoning_effort:
    description:
      - Optional reasoning effort value.
    type: str
  tools:
    description:
      - Optional tools setting.
      - May be a category string such as C(read-only) or an explicit list of tool names.
    type: raw
  metadata:
    description:
      - Additional front matter keys.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Create a project Factory Droid reviewer
  df12.agent_configs.factory_droid_droid:
    name: Reviewer
    scope: project
    project_dir: /srv/my-repo
    description: Review changes and identify concrete risks.
    model: inherit
    reasoning_effort: high
    tools:
      - Read
      - Edit
      - Execute
    body: |
      Review the supplied changes and highlight correctness issues.

- name: Remove a user Factory Droid custom droid
  df12.agent_configs.factory_droid_droid:
    name: Reviewer
    scope: user
    state: absent
"""

RETURN = r"""
path:
  description: Managed droid file path.
  returned: always
  type: str
"""

SLUG_PATTERN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9_-])?")


class FactoryDroidPathResolutionError(ValueError):
    """Signal an invalid or unresolvable Factory Droid path."""


class FactoryDroidDroidParams(typ.TypedDict):
    """Factory Droid parameters read by this module's pure helpers.

    ``name`` is the one value the helpers cannot derive, so it is the only
    required key.  The rest are optional because each helper reads the subset
    it needs and because ``validate_frontmatter_params`` decides at runtime
    which keys a present-state run has to supply.  ``tools`` is ``raw`` in
    ``argument_spec`` and ``metadata`` is an open mapping, because operators
    choose what a droid definition carries.
    """

    name: str
    state: typ.NotRequired[str]
    scope: typ.NotRequired[str]
    slug: typ.NotRequired[str | None]
    path: typ.NotRequired[str | None]
    project_dir: typ.NotRequired[str | None]
    description: typ.NotRequired[str | None]
    body: typ.NotRequired[str]
    model: typ.NotRequired[str | None]
    reasoning_effort: typ.NotRequired[str | None]
    tools: typ.NotRequired[ConfigurationValue | None]
    metadata: typ.NotRequired[ConfigurationMapping | None]


def validate_frontmatter_params(params: FactoryDroidDroidParams) -> None:
    """Validate the parameters needed to build Factory Droid front matter.

    Parameters
    ----------
    params : FactoryDroidDroidParams
        Module parameters describing the droid.

    Raises
    ------
    ValueError
        If the state is ``present`` and the body is empty.
    """
    if (
        params.get("state", "present") == "present"
        and not params.get("body", "").strip()
    ):
        msg = "body must be non-empty when state=present"
        raise ValueError(msg)


def build_frontmatter(params: FactoryDroidDroidParams) -> ConfigurationMapping:
    """Build Factory Droid front matter from plain parameters.

    Parameters
    ----------
    params : FactoryDroidDroidParams
        Module parameters describing the droid.

    Returns
    -------
    ConfigurationMapping
        Managed front matter with ``None`` values removed.
    """
    validate_frontmatter_params(params)
    base = {
        "name": params["name"],
        "description": params.get("description"),
        "model": params.get("model"),
        "reasoningEffort": params.get("reasoning_effort"),
        "tools": params.get("tools"),
    }
    return _agent_config_common.normalize_mapping_order(
        _agent_config_common.merge_dicts(base, params.get("metadata") or {}),
        ["name", "description", "model", "reasoningEffort", "tools"],
    )


def _resolve_droid_file_path(droids_directory: str, slug: str) -> str:
    """Resolve a Droid slug to a file directly beneath its managed directory.

    Returns
    -------
    str
        The resolved markdown file path beneath the managed Droid directory.

    Raises
    ------
    FactoryDroidPathResolutionError
        If the path cannot be resolved safely beneath the managed Droid
        directory.
    """
    try:
        resolved_directory = Path(droids_directory).resolve()
        resolved_path = (resolved_directory / f"{slug}.md").resolve()
    except OSError as exc:
        message = f"could not resolve Factory Droid path: {exc}"
        raise FactoryDroidPathResolutionError(message) from exc
    if resolved_path.parent != resolved_directory:
        message = "slug must resolve inside the Factory Droid directory"
        raise FactoryDroidPathResolutionError(message)
    return str(resolved_path)


def resolve_path(params: FactoryDroidDroidParams) -> str:
    """Resolve the managed Factory Droid file path.

    Parameters
    ----------
    params : FactoryDroidDroidParams
        Module parameters describing the droid.

    Returns
    -------
    str
        Path to the managed droid file.

    Raises
    ------
    FactoryDroidPathResolutionError
        If the slug is not a valid filename, or if the managed directory
        cannot be resolved for the requested scope.
    """
    path = params.get("path")
    if path:
        return path
    slug = params.get("slug") or _agent_config_common.slugify(params["name"])
    if SLUG_PATTERN.fullmatch(slug) is None:
        message = (
            "slug must be a filename: it must start with a letter or number, "
            "use only letters, numbers, dots, underscores, or hyphens, and not "
            "end with a dot"
        )
        raise FactoryDroidPathResolutionError(message)
    try:
        droids_directory = _agent_config_common.resolve_scoped_config_path(
            path=None,
            scope=params.get("scope", "user"),
            project_dir=params.get("project_dir"),
            user_path="~/.factory/droids",
            project_relative_path=".factory/droids",
        )
    except ValueError as exc:
        raise FactoryDroidPathResolutionError(str(exc)) from exc
    return _resolve_droid_file_path(droids_directory, slug)


def _prepare_droid_resource(
    params: cabc.Mapping[str, typ.Any],
) -> tuple[str, cabc.Mapping[str, typ.Any]]:
    """Resolve the droid path and build its front matter.

    Returns
    -------
    tuple[str, Mapping[str, Any]]
        The resolved droid path and its front matter.
    """
    typed_params = typ.cast("FactoryDroidDroidParams", params)
    return _markdown_command.prepare_markdown_resource(
        typed_params,
        resolve_path=resolve_path,
        build_frontmatter=build_frontmatter,
    )


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            **_markdown_command.MARKDOWN_COMMAND_ARGUMENTS,
            "model": {"type": "str"},
            "reasoning_effort": {"type": "str"},
            "tools": {"type": "raw"},
            "metadata": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    try:
        droid_path, droid_frontmatter = _prepare_droid_resource(module.params)
    except ValueError as droid_error:
        module.fail_json(msg=str(droid_error))

    _markdown_command.apply_markdown_resource(module, droid_path, droid_frontmatter)


if __name__ == "__main__":
    main()
