#!/usr/bin/python
"""Manage goose recipe files.

goose configures reusable sub-agents through *recipe* YAML files. Each recipe
declares an identity, instructions, and optional extensions, parameters, and
prompt. This module renders one recipe file under
``~/.config/goose/recipes/<slug>.yaml``.
"""

import dataclasses
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_validators as _validators,
)

DOCUMENTATION = r"""
---
module: goose_recipe
short_description: Manage goose recipe files
version_added: "1.0.0"
description:
  - Render a goose recipe YAML file under C(~/.config/goose/recipes/<slug>.yaml).
  - Recipes are goose's reusable sub-agent configuration unit.
options:
  name:
    description:
      - Recipe display name; used as the default C(id) and C(title).
    type: str
    required: true
  id:
    description:
      - Stable recipe identifier.
      - Defaults to a slug derived from C(name).
    type: str
  slug:
    description:
      - Recipe file basename (without extension).
      - Defaults to a slug derived from C(name).
    type: str
  state:
    description:
      - Whether the recipe should exist.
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
      - Exact recipe file path to manage.
      - Overrides C(scope), C(project_dir), and C(slug).
    type: path
  version:
    description:
      - Recipe version string.
    type: str
    default: "1.0.0"
  title:
    description:
      - Human-readable recipe title.
      - Defaults to C(name).
    type: str
  description:
    description:
      - Recipe description.
      - Required when C(state=present).
    type: str
  instructions:
    description:
      - System instructions for the sub-agent.
      - Required when C(state=present).
    type: str
  activities:
    description:
      - Optional list of suggested activities.
    type: list
    elements: str
  extensions:
    description:
      - Optional list of extension definitions the recipe requires.
    type: list
    elements: dict
  parameters:
    description:
      - Optional list of recipe parameter definitions.
    type: list
    elements: dict
  prompt:
    description:
      - Optional initial prompt.
    type: str
  settings:
    description:
      - Optional recipe settings mapping (for example model overrides).
    type: dict
  extra:
    description:
      - Additional raw keys merged into the recipe document.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Render a goose sub-agent recipe
  df12.agent_configs.goose_recipe:
    name: wyvern
    description: Fast reconnaissance sub-agent.
    instructions: |
      You are wyvern, a fast reconnaissance agent.
"""

RETURN = r"""
path:
  description: Managed recipe path.
  returned: always
  type: str
recipe:
  description: Effective recipe document.
  returned: when state == 'present'
  type: dict
"""

ARGUMENT_SPEC: dict = {
    "name": {"type": "str", "required": True},
    "id": {"type": "str"},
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
    "title": {"type": "str"},
    "description": {"type": "str"},
    "instructions": {"type": "str"},
    "activities": {"type": "list", "elements": "str"},
    "extensions": {"type": "list", "elements": "dict"},
    "parameters": {"type": "list", "elements": "dict"},
    "prompt": {"type": "str"},
    "settings": {"type": "dict"},
    "extra": {"type": "dict", "default": {}},
}

REQUIRED_IF: list = [["state", "present", ["description", "instructions"]]]

"""The parameters this module accepts, declared once at the top level.

``main`` is what a Large Method check measures, and an inline spec put
the parameter vocabulary inside it. The vocabulary is a fact about the
module rather than a step in its run, and ``codex_cli_hook`` already
keeps it here.
"""


MANAGED_KEYS = frozenset({
    "id",
    "version",
    "title",
    "description",
    "instructions",
    "activities",
    "extensions",
    "parameters",
    "prompt",
    "settings",
})


@dataclasses.dataclass(frozen=True, slots=True)
class RecipeParams:
    """Value object encapsulating the parameters of one goose recipe."""

    id: str
    version: str
    title: str
    description: str
    instructions: str
    activities: list[str] | None = None
    extensions: list[dict[str, typ.Any]] | None = None
    parameters: list[dict[str, typ.Any]] | None = None
    prompt: str | None = None
    settings: dict[str, typ.Any] | None = None
    extra: dict[str, typ.Any] = dataclasses.field(default_factory=dict)


def build_recipe_document(params: RecipeParams) -> dict[str, typ.Any]:
    """Build a goose recipe document from domain parameters.

    Returns
    -------
    dict[str, Any]
        The recipe document assembled from the supplied parameters.

    Raises
    ------
    ValueError
        If recipe values are missing, invalid, or conflict with managed
        fields.
    """
    conflicting = set(params.extra) & MANAGED_KEYS
    if conflicting:
        msg = (
            "extra cannot override managed recipe fields: "
            f"{', '.join(sorted(conflicting))}"
        )
        raise ValueError(msg)
    document: dict[str, typ.Any] = {
        "id": params.id,
        "version": params.version,
        "title": params.title,
        "description": params.description,
        "instructions": params.instructions,
    }
    document.update(
        _agent_config_common.clean_dict({
            "activities": params.activities,
            "extensions": params.extensions,
            "parameters": params.parameters,
            "prompt": params.prompt,
            "settings": params.settings,
        })
    )
    document.update(params.extra)
    return document


def _validate_present_recipe_params(params: dict[str, typ.Any]) -> None:
    """Validate recipe parameters that are required only when present.

    Raises
    ------
    ValueError
        If required present-state recipe parameters are missing or invalid.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by require_when on this module's behalf.
    for key in ("description", "instructions"):
        _validators.require_when(params, field=key, selector="state", value="present")


def _recipe_locations(slug: str) -> _agent_config_common.ScopedConfigLocations:
    """Return where this resource lives, and how it is reported.

    Returns
    -------
    ScopedConfigLocations
        The resource's two base directories and its reporting wording.
    """
    return _agent_config_common.ScopedConfigLocations(
        user_path=str(Path("~/.config/goose/recipes") / f"{slug}.yaml"),
        project_relative_path=str(Path(".goose/recipes") / f"{slug}.yaml"),
        subject="goose recipe path",
        addressed_by=("name", "scope"),
    )


def _build_desired_recipe(
    module: AnsibleModule, slug: str
) -> dict[str, typ.Any] | None:
    """Validate params and build the desired recipe; return None for absent.

    Returns
    -------
    dict[str, Any] | None
        The desired recipe document, or None when the requested state is
        absent.
    """

    def build() -> dict[str, typ.Any]:
        """Validate and assemble the recipe the present state stores.

        Returns
        -------
        dict[str, Any]
            The recipe document the present state stores.
        """
        _validate_present_recipe_params(module.params)
        recipe_params = RecipeParams(
            id=module.params.get("id") or slug,
            version=module.params["version"],
            title=module.params.get("title") or module.params["name"],
            description=module.params["description"],
            instructions=module.params["instructions"],
            activities=module.params.get("activities"),
            extensions=module.params.get("extensions"),
            parameters=module.params.get("parameters"),
            prompt=module.params.get("prompt"),
            settings=module.params.get("settings"),
            extra=module.params.get("extra") or {},
        )
        return build_recipe_document(recipe_params)

    return _validators.require_present(module, build=build)


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec=ARGUMENT_SPEC,
        required_if=REQUIRED_IF,
        supports_check_mode=True,
    )

    slug = module.params.get("slug") or _agent_config_common.slugify(
        module.params["name"]
    )
    path = _agent_config_common.resolve_scoped_config_or_fail(
        module, locations=_recipe_locations(slug)
    )
    existed_before = Path(_agent_config_common.expand_path(path)).exists()
    desired = _build_desired_recipe(module, slug)

    if module.params["state"] == "present":
        changed = _agent_config_common.write_text_if_changed(
            module, path, _agent_config_common.dump_yaml(desired)
        )
    else:
        changed = _agent_config_common.remove_path(module, path, recursive=False)

    transition = _agent_config_common._state_transition(
        changed=changed,
        existed_before=existed_before,
        state=module.params["state"],
    )
    _agent_config_common.log_operation(
        module,
        "goose_recipe",
        action=transition,
        path=path,
        name=module.params["name"],
        slug=slug,
        scope=module.params["scope"],
        state=module.params["state"],
        changed=changed,
    )
    result: dict[str, typ.Any] = {
        "changed": changed,
        "path": path,
        "scope": module.params["scope"],
        "slug": slug,
        "name": module.params["name"],
        "state_transition": transition,
    }
    if module.params["state"] == "present":
        result["recipe"] = desired
    module.exit_json(**result)


if __name__ == "__main__":
    main()
