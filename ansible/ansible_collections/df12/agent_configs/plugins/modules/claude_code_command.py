#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
r"""Manage Claude Code slash command Markdown files.

This Ansible module creates, updates, or removes Claude Code command files in
user or project scopes while preserving predictable front matter and command
body content. It is useful for provisioning shared slash commands across
developer machines and repositories. Expected inputs include ``name``,
``description``, ``body``, ``scope``, optional ``project_dir`` or ``path``, and
``state``; outputs include the managed command ``path`` and normal Ansible
change status.

Example playbook task::

    - name: Create a project command
      df12.agent_configs.claude_code_command:
        name: Deploy
        scope: project
        project_dir: /srv/my-repo
        description: Run the deployment workflow.
        body: Deploy this service using scripts/deploy.

Example ad-hoc call::

    ansible localhost -m df12.agent_configs.claude_code_command \\
      -a "name=Deploy description='Run deployment' body='Deploy this service'"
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
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    markdown_command as _markdown_command,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

DOCUMENTATION = r"""
---
module: claude_code_command
short_description: Manage Claude Code slash commands
version_added: "1.0.0"
description:
  - Manage Claude Code slash command Markdown files in C(.claude/commands/) or
    C(~/.claude/commands/).
options:
  name:
    description:
      - Command display name.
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
      - Configuration scope.
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project).
    type: path
  path:
    description:
      - Exact command Markdown file to manage.
      - Overrides C(scope), C(project_dir), and C(slug).
    type: path
  description:
    description:
      - Command description used in front matter.
    type: str
  body:
    description:
      - Markdown body for the command file.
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
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Create a project slash command
  df12.agent_configs.claude_code_command:
    name: Deploy
    scope: project
    project_dir: /srv/my-repo
    description: Run the project deployment workflow.
    body: |
      Deploy this service using the scripts in scripts/deploy.

- name: Remove a user slash command
  df12.agent_configs.claude_code_command:
    name: Deploy
    scope: user
    state: absent
"""

RETURN = r"""
path:
  description: Managed command path.
  returned: always
  type: str
"""


COMMAND_LOCATIONS = _agent_config_common.SlugScopedLocations(
    user_base="~/.claude/commands",
    project_base=".claude/commands",
    slug_suffix=".md",
)


class ClaudeCodeCommandParams(typ.TypedDict):
    """Claude Code command parameters read by this module's pure helpers.

    ``name`` is the one value the helpers cannot derive, so it is the only
    required key.  The rest are optional because each helper reads the subset
    it needs and because ``validate_frontmatter_params`` decides at runtime
    which keys a present-state run has to supply.  ``metadata`` stays an open
    mapping: operators choose their own front matter keys.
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


def resolve_path(params: ClaudeCodeCommandParams) -> str:
    """Resolve the managed Claude command file path.

    Parameters
    ----------
    params : ClaudeCodeCommandParams
        Module parameters describing the command.

    Returns
    -------
    str
        Path to the managed command file.

    Notes
    -----
    Path resolution failures surface as ``ValueError`` from
    ``resolve_scoped_config_path``; ``main()`` translates them into a failed
    module result.
    """
    return _agent_config_common.resolve_slug_scoped_path(
        params,
        locations=COMMAND_LOCATIONS,
        slugify=_agent_config_common.slugify,
    )


def _prepare_command_resource(
    params: cabc.Mapping[str, typ.Any],
) -> tuple[str, cabc.Mapping[str, typ.Any]]:
    """Resolve the command path and build its front matter.

    Returns
    -------
    tuple[str, Mapping[str, Any]]
        The resolved command path and its front matter.
    """
    typed_params = typ.cast("ClaudeCodeCommandParams", params)
    return _markdown_command.prepare_markdown_resource(
        typed_params,
        resolve_path=resolve_path,
        build_frontmatter=(_frontmatter_common.build_claude_code_frontmatter),
    )


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            **_markdown_command.MARKDOWN_COMMAND_ARGUMENTS,
            "allowed_tools": {"type": "list", "elements": "str"},
            "disable_model_invocation": {"type": "bool"},
            "metadata": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    try:
        command_path, command_frontmatter = _prepare_command_resource(module.params)
    except ValueError as command_error:
        module.fail_json(msg=str(command_error))

    _markdown_command.apply_markdown_resource(module, command_path, command_frontmatter)


if __name__ == "__main__":
    main()
