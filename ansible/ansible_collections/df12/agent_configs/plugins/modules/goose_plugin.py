#!/usr/bin/python
"""Manage a goose Open-Plugins plugin directory.

goose discovers hooks through the Open Plugins specification: a plugin lives in
``~/.agents/plugins/<slug>/`` and declares ``plugin.json`` plus
``hooks/hooks.json``. This module renders those files idempotently.
"""

import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.goose_ops import (
    build_hooks_document as build_hooks_document,
)

DOCUMENTATION = r"""
---
module: goose_plugin
short_description: Manage a goose Open-Plugins plugin directory
version_added: "1.0.0"
description:
  - Manage a goose plugin under C(~/.agents/plugins/<slug>/) following the Open Plugins
    specification.
  - Writes C(plugin.json) and C(hooks/hooks.json) mapping lifecycle events to command
    hooks.
options:
  name:
    description:
      - Plugin display name.
    type: str
    required: true
  slug:
    description:
      - Directory name for the plugin.
      - Defaults to a slug derived from C(name).
    type: str
  state:
    description:
      - Whether the plugin should exist.
    type: str
    choices: [present, absent]
    default: present
  scope:
    description:
      - Plugin location scope.
    type: str
    choices: [user, project]
    default: user
  project_dir:
    description:
      - Project root used when C(scope=project).
    type: path
  path:
    description:
      - Exact plugin directory to manage.
      - Overrides C(scope), C(project_dir), and C(slug).
    type: path
  version:
    description:
      - Plugin version string written to C(plugin.json).
    type: str
    default: "1.0.0"
  description:
    description:
      - Plugin description written to C(plugin.json).
    type: str
  hooks:
    description:
      - Lifecycle hooks to register.
      - Each item requires C(event) and C(command); C(matcher), C(timeout), and C(type)
        are optional.
    type: list
    elements: dict
    default: []
  manifest_extra:
    description:
      - Additional raw keys merged into C(plugin.json).
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install the goose quality-gate plugin
  df12.agent_configs.goose_plugin:
    name: goose-quality-gate
    description: Run the repository quality gate when a session ends.
    hooks:
      - event: SessionEnd
        command: post-turn-quality-stop-hook
        timeout: 600
"""

RETURN = r"""
directory:
  description: Managed plugin directory.
  returned: always
  type: str
paths:
  description: Changed paths.
  returned: when changed
  type: list
  elements: str
"""

MANAGED_MANIFEST_KEYS = frozenset({"name", "version", "description"})


ARGUMENT_SPEC: dict = {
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
    "version": {"type": "str", "default": "1.0.0"},
    "description": {"type": "str"},
    "hooks": {"type": "list", "elements": "dict", "default": []},
    "manifest_extra": {"type": "dict", "default": {}},
}


def build_plugin_manifest(
    *,
    name: str,
    version: str,
    description: str | None,
    manifest_extra: dict[str, typ.Any] | None = None,
) -> dict[str, typ.Any]:
    """Build the ``plugin.json`` manifest from domain parameters.

    Returns
    -------
    dict[str, Any]
        The plugin manifest with managed values and permitted extra fields.

    Raises
    ------
    ValueError
        If extra fields attempt to replace managed manifest fields.
    """
    extra = manifest_extra or {}
    conflicting = set(extra) & MANAGED_MANIFEST_KEYS
    if conflicting:
        msg = (
            "manifest_extra cannot override managed manifest fields: "
            f"{', '.join(sorted(conflicting))}"
        )
        raise ValueError(msg)
    manifest = _agent_config_common.clean_dict({
        "name": name,
        "version": version,
        "description": description,
    })
    manifest.update(extra)
    return manifest


def _plugin_locations(slug: str) -> _agent_config_common.ScopedConfigLocations:
    """Return where this resource lives, and how it is reported.

    Returns
    -------
    ScopedConfigLocations
        The resource's two base directories and its reporting wording.
    """
    return _agent_config_common.ScopedConfigLocations(
        user_path=str(Path("~/.agents/plugins") / slug),
        project_relative_path=str(Path(".agents/plugins") / slug),
        subject="goose plugin directory",
        addressed_by=("name", "scope"),
    )


def _ensure_directory_checked(
    module: AnsibleModule, directory: str, changes: _agent_config_common.ChangeSet
) -> None:
    """Create *directory* when missing, honouring check mode."""
    if Path(_agent_config_common.expand_path(directory)).is_dir():
        return
    if module.check_mode:
        changes.note(changed=True, path=directory)
    else:
        changes.note(
            changed=_agent_config_common.ensure_directory(directory), path=directory
        )


def _write_hooks_files(
    module: AnsibleModule,
    directory: str,
    document: dict[str, typ.Any],
    changes: _agent_config_common.ChangeSet,
) -> None:
    """Ensure the hooks subdirectory exists and write hooks/hooks.json."""
    hooks_dir = str(Path(_agent_config_common.expand_path(directory)) / "hooks")
    _ensure_directory_checked(module, hooks_dir, changes)
    hooks_path = str(Path(hooks_dir) / "hooks.json")
    changes.note(
        changed=_agent_config_common.write_json_if_changed(
            module, hooks_path, document
        ),
        path=hooks_path,
    )


def _render_plugin_files(
    module: AnsibleModule, directory: str
) -> _agent_config_common.ChangeSet:
    """Render plugin.json and hooks/hooks.json, returning the change set.

    Returns
    -------
    ChangeSet
        The change set for the plugin manifest and hooks document.
    """
    changes = _agent_config_common.ChangeSet()
    _ensure_directory_checked(module, directory, changes)

    try:
        manifest = build_plugin_manifest(
            name=module.params["name"],
            version=module.params["version"],
            description=module.params.get("description"),
            manifest_extra=module.params.get("manifest_extra") or {},
        )
        document = build_hooks_document(module.params.get("hooks") or [])
    except ValueError as exc:
        return module.fail_json(msg=str(exc))

    manifest_path = str(
        Path(_agent_config_common.expand_path(directory)) / "plugin.json"
    )
    changes.note(
        changed=_agent_config_common.write_json_if_changed(
            module, manifest_path, manifest
        ),
        path=manifest_path,
    )
    _write_hooks_files(module, directory, document, changes)
    return changes


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec=ARGUMENT_SPEC,
        supports_check_mode=True,
    )

    slug = module.params.get("slug") or _agent_config_common.slugify(
        module.params["name"]
    )
    directory = _agent_config_common.resolve_scoped_config_or_fail(
        module, locations=_plugin_locations(slug)
    )
    existed_before = Path(_agent_config_common.expand_path(directory)).is_dir()

    if module.params["state"] == "present":
        changes = _render_plugin_files(module, directory)
    else:
        changes = _agent_config_common.ChangeSet()
        changes.note(
            changed=_agent_config_common.remove_path(module, directory, recursive=True),
            path=directory,
        )

    transition = _agent_config_common._state_transition(
        changed=changes.changed,
        existed_before=existed_before,
        state=module.params["state"],
    )
    _agent_config_common.log_operation(
        module,
        "goose_plugin",
        action=transition,
        path=directory,
        name=module.params["name"],
        slug=slug,
        scope=module.params["scope"],
        state=module.params["state"],
        changed=changes.changed,
        changed_paths=changes.paths,
    )
    module.exit_json(
        changed=changes.changed,
        directory=directory,
        paths=changes.paths,
        scope=module.params["scope"],
        slug=slug,
        name=module.params["name"],
        state_transition=transition,
    )


if __name__ == "__main__":
    main()
