#!/usr/bin/python
"""Manage goose custom provider definitions.

The goose_custom_provider.py Ansible module creates, updates, or removes a
single goose custom-provider JSON document under
``~/.config/goose/custom_providers/<name>.json`` by default. goose reads these
documents to register language-model providers that expose Anthropic-,
OpenAI-, or Ollama-compatible endpoints, making their models selectable as
C(GOOSE_PROVIDER)/C(GOOSE_MODEL) without any code change.

Each file holds exactly one provider. API keys are never written here; the
provider names an C(api_key_env) environment variable that goose resolves from
the keyring or C(secrets.yaml). Use the companion goose_secret module to write
that secret on headless hosts.

The whole read-modify-write cycle holds an exclusive advisory lock on the
sibling ``<name>.lock`` file, so cooperative processes on the same host take
turns instead of losing each other's updates. The lock survives the atomic
replacement write, but it does not protect files shared over NFS, or writers
that ignore it.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    goose_provider_definition as _goose_provider_definition,
)

# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)


DOCUMENTATION = r"""
---
module: goose_custom_provider
short_description: Manage goose custom provider definitions
version_added: "1.0.0"
description:
  - Manage a goose custom provider JSON document under
    C(~/.config/goose/custom_providers/).
  - Each provider lives in its own file named C(<name>.json); this module owns the whole
    document.
  - API keys are never stored here; the provider references C(api_key_env) which goose
    resolves
    from the keyring or C(secrets.yaml).
options:
  name:
    description:
      - Provider name (also the file stem under C(custom_providers/)).
    type: str
    required: true
  state:
    description:
      - Whether the provider document should exist.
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
      - Exact provider JSON path to manage.
      - Overrides C(scope) and C(project_dir).
    type: path
  engine:
    description:
      - Provider engine compatibility mode.
    type: str
    choices: [anthropic, openai, ollama]
    default: anthropic
  display_name:
    description:
      - Human-readable provider label shown by goose.
    type: str
  description:
    description:
      - Human-readable provider description.
    type: str
  api_key_env:
    description:
      - Name of the environment variable goose resolves for this provider's API key.
    type: str
  base_url:
    description:
      - Provider base URL.
    type: str
  models:
    description:
      - List of models offered by the provider.
      - Each entry is a mapping with C(name) and optional C(context_limit).
    type: list
    elements: dict
    default: []
  headers:
    description:
      - Additional HTTP headers sent with every request.
    type: dict
  supports_streaming:
    description:
      - Whether the provider supports streaming responses.
    type: bool
  requires_auth:
    description:
      - Whether the provider requires authentication.
    type: bool
  extra:
    description:
      - Additional raw keys to merge into the provider definition.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Register the DeepSeek Anthropic-compatible provider
  df12.agent_configs.goose_custom_provider:
    name: deepseek
    engine: anthropic
    display_name: DeepSeek
    api_key_env: DEEPSEEK_API_KEY
    base_url: https://api.deepseek.com/anthropic
    models:
      - name: deepseek-v4-pro
        context_limit: 131072
      - name: deepseek-v4-pro[1m]
        context_limit: 1000000
      - name: deepseek-v4-flash
        context_limit: 131072

- name: Remove a custom provider
  df12.agent_configs.goose_custom_provider:
    name: deepseek
    state: absent
"""

RETURN = r"""
path:
  description: Managed provider JSON path.
  returned: always
  type: str
provider:
  description: Effective provider definition.
  returned: when state == 'present'
  type: dict
"""


def _provider_locations(
    module: AnsibleModule,
) -> _agent_config_common.ScopedConfigLocations:
    """Return where this resource lives, and how it is reported.

    Returns
    -------
    ScopedConfigLocations
        The resource's two base directories and its reporting wording.
    """
    relative = str(Path("custom_providers") / f"{module.params['name']}.json")
    return _agent_config_common.ScopedConfigLocations(
        user_path=str(Path("~/.config/goose") / relative),
        project_relative_path=str(Path(".goose") / relative),
        subject="goose custom provider path",
        addressed_by=("name", "scope"),
    )


def _apply_present(
    module: AnsibleModule,
    path: str,
    existing: object,
    desired: dict[str, typ.Any] | None,
) -> tuple[bool, dict[str, typ.Any] | None]:
    """Write the provider file if the content has changed.

    Returns
    -------
    tuple[bool, dict[str, Any] | None]
        A pair of the change flag and the effective desired provider mapping.
    """
    changed = False
    if existing != desired:
        changed = _agent_config_common.write_json_if_changed(module, path, desired)
    return changed, desired


def _apply_absent(
    module: AnsibleModule,
    path: str,
    existing: object,
    *,
    existed_before: bool,
) -> tuple[bool, dict[str, typ.Any] | None]:
    """Remove the provider file if it exists.

    Returns
    -------
    tuple[bool, dict[str, Any] | None]
        A pair of the change flag and the removed provider mapping, or ``None``
        when the existing file did not contain a provider mapping.
    """
    effective = existing if isinstance(existing, dict) else None
    changed = False
    if existed_before:
        changed = _agent_config_common.remove_path(module, path)
    return changed, effective


def manage_custom_provider(
    module: AnsibleModule,
    path: str,
    desired: dict[str, typ.Any] | None,
    state: str,
) -> tuple[bool, dict[str, typ.Any] | None]:
    """Create, update, or remove a goose custom provider document.

    Returns
    -------
    tuple[bool, dict[str, Any] | None]
        Whether the provider document changed and its effective definition, or None when
        absent.
    """
    path = _agent_config_common.expand_path(path)
    if _agent_config_common.absent_state_skips_transaction(module, path, state=state):
        return False, None
    with _agent_config_common.module_file_lock(module, path):
        existed_before = Path(path).exists()
        existing = (
            _agent_config_common.load_json_file_or_fail(module, path, default={})
            if existed_before
            else None
        )

        if state == "present":
            changed, effective = _apply_present(module, path, existing, desired)
        else:
            changed, effective = _apply_absent(
                module, path, existing, existed_before=existed_before
            )

    _agent_config_common.log_operation(
        module,
        "goose_custom_provider",
        path=path,
        name=module.params["name"],
        state=state,
        changed=changed,
        check_mode=module.check_mode,
    )
    return changed, effective


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str", "required": True},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
            "project_dir": {"type": "path"},
            "path": {"type": "path"},
            "engine": {
                "type": "str",
                "choices": ["anthropic", "openai", "ollama"],
                "default": "anthropic",
            },
            "display_name": {"type": "str"},
            "description": {"type": "str"},
            "api_key_env": {"type": "str"},
            "base_url": {"type": "str"},
            "models": {"type": "list", "elements": "dict", "default": []},
            "headers": {"type": "dict"},
            "supports_streaming": {"type": "bool"},
            "requires_auth": {"type": "bool"},
            "extra": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    path = _agent_config_common.resolve_scoped_config_or_fail(
        module, locations=_provider_locations(module)
    )

    desired: dict[str, typ.Any] | None = None
    if module.params["state"] == "present":
        try:
            desired = _goose_provider_definition.build_provider_definition(
                module.params
            )
        except (TypeError, ValueError) as exc:
            module.fail_json(msg=str(exc))

    changed, effective = manage_custom_provider(
        module=module,
        path=path,
        desired=desired,
        state=module.params["state"],
    )

    result: dict[str, typ.Any] = {
        "changed": changed,
        "path": path,
        "name": module.params["name"],
    }
    if module.params["state"] == "present" and effective is not None:
        result["provider"] = effective

    module.exit_json(**result)


if __name__ == "__main__":
    main()
