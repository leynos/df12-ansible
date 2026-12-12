#!/usr/bin/python
"""Manage the goose global hints file (``.goosehints``).

goose appends the contents of ``~/.config/goose/.goosehints`` to the system
prompt on every request. This module manages a single delimited block within
that file so operator-authored hints outside the block are preserved.
"""

import re
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)

DOCUMENTATION = r"""
---
module: goose_hints
short_description: Manage the goose global hints file
version_added: "1.0.0"
description:
  - Manage a delimited managed block within C(~/.config/goose/.goosehints).
  - goose appends the hints file to the system prompt; this module preserves operator
    content outside the managed block.
options:
  content:
    description:
      - Hints body written inside the managed block.
      - Required when C(state=present).
    type: str
  marker:
    description:
      - Identifier embedded in the managed block markers.
    type: str
    default: goose-hints
  state:
    description:
      - Whether the managed block should exist.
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
      - Exact C(.goosehints) path to manage.
      - Overrides C(scope) and C(project_dir).
    type: path
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Manage the global goose hints
  df12.agent_configs.goose_hints:
    content: |
      Read AGENTS.md before making changes.
      Prefer Makefile targets over raw commands.

- name: Remove the managed goose hints block
  df12.agent_configs.goose_hints:
    state: absent
"""

RETURN = r"""
path:
  description: Managed hints path.
  returned: always
  type: str
"""


def _begin_marker(marker: str) -> str:
    """Return the opening managed-block marker for *marker*.

    Returns
    -------
    str
        The opening marker delimiting the managed block.
    """
    return f"<!-- BEGIN ANSIBLE MANAGED BLOCK: {marker} -->"


def _end_marker(marker: str) -> str:
    """Return the closing managed-block marker for *marker*.

    Returns
    -------
    str
        The closing marker delimiting the managed block.
    """
    return f"<!-- END ANSIBLE MANAGED BLOCK: {marker} -->"


def render_managed_block(marker: str, content: str) -> str:
    """Render the delimited managed block for *content*.

    Returns
    -------
    str
        The complete managed block, including its opening and closing
        markers.
    """
    body = _agent_config_common.ensure_unicode_text(content).rstrip("\n")
    begin = _begin_marker(marker)
    end = _end_marker(marker)
    if body:
        return f"{begin}\n{body}\n{end}\n"
    return f"{begin}\n{end}\n"


def _block_pattern(marker: str) -> re.Pattern[str]:
    """Return a regex matching an existing managed block for *marker*.

    Returns
    -------
    re.Pattern[str]
        A compiled pattern that matches the managed block for the supplied
        marker.
    """
    return re.compile(
        re.escape(_begin_marker(marker)) + r".*?" + re.escape(_end_marker(marker)),
        re.DOTALL,
    )


def upsert_managed_block(existing: str, marker: str, content: str) -> str:
    """Insert or replace the managed block, preserving surrounding content.

    Returns
    -------
    str
        The updated file text with the managed block inserted or replaced.
    """
    block = render_managed_block(marker, content)
    pattern = _block_pattern(marker)
    if pattern.search(existing):
        return pattern.sub(lambda _match: block.rstrip("\n"), existing, count=1)
    prefix = _agent_config_common.ensure_unicode_text(existing).rstrip("\n")
    if prefix:
        return f"{prefix}\n\n{block}"
    return block


def remove_managed_block(existing: str, marker: str) -> str:
    """Remove the managed block, preserving surrounding content.

    Returns
    -------
    str
        The file text with the managed block removed.
    """
    pattern = re.compile(
        r"\n*"
        + re.escape(_begin_marker(marker))
        + r".*?"
        + re.escape(_end_marker(marker))
        + r"\n?",
        re.DOTALL,
    )
    return pattern.sub("", _agent_config_common.ensure_unicode_text(existing))


# Where this resource lives, and how a failed resolution is reported.
HINTS_LOCATIONS = _agent_config_common.ScopedConfigLocations(
    user_path="~/.config/goose/.goosehints",
    project_relative_path=str(Path(".goosehints")),
    subject="goose hints path",
    addressed_by=("scope",),
)


def _apply_present(module: AnsibleModule, path: str, marker: str) -> bool:
    """Write the managed block, returning whether the file changed.

    Returns
    -------
    bool
        Whether the managed block was added or changed.
    """
    existing = _agent_config_common.read_text(path) or ""
    desired = upsert_managed_block(existing, marker, module.params["content"])
    return _agent_config_common.write_text_if_changed(module, path, desired)


def _apply_absent(module: AnsibleModule, path: str, marker: str) -> bool:
    """Remove the managed block, returning whether the file changed.

    Returns
    -------
    bool
        Whether removing the managed block changed the file.
    """
    existing = _agent_config_common.read_text(path)
    if existing is None:
        return False
    desired = remove_managed_block(existing, marker)
    if desired.strip():
        return _agent_config_common.write_text_if_changed(module, path, desired)
    return _agent_config_common.remove_path(module, path, recursive=False)


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            "content": {"type": "str"},
            "marker": {"type": "str", "default": "goose-hints"},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
            "project_dir": {"type": "path"},
            "path": {"type": "path"},
        },
        required_if=[["state", "present", ["content"]]],
        supports_check_mode=True,
    )

    path = _agent_config_common.resolve_scoped_config_or_fail(
        module, locations=HINTS_LOCATIONS
    )
    marker = module.params["marker"]
    existed_before = Path(_agent_config_common.expand_path(path)).exists()

    if module.params["state"] == "present":
        changed = _apply_present(module, path, marker)
    else:
        changed = _apply_absent(module, path, marker)

    transition = _agent_config_common._state_transition(
        changed=changed,
        existed_before=existed_before,
        state=module.params["state"],
    )
    _agent_config_common.log_operation(
        module,
        "goose_hints",
        action=transition,
        path=path,
        scope=module.params["scope"],
        state=module.params["state"],
        changed=changed,
    )
    module.exit_json(
        changed=changed,
        path=path,
        scope=module.params["scope"],
        state_transition=transition,
    )


if __name__ == "__main__":
    main()
