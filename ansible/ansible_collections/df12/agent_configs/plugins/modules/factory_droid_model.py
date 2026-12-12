#!/usr/bin/python
"""Manage Factory Droid custom model definitions.

The factory_droid_model.py Ansible module creates, updates, or removes entries
from Factory Droid's ``customModels`` list in ``~/.factory/settings.json`` by
default. Factory's BYOK configuration uses these entries to route Droid model
requests to OpenAI-compatible or Anthropic-compatible endpoints.

Example playbook task::

    - name: Configure a DeepSeek Anthropic-compatible model
      df12.agent_configs.factory_droid_model:
        model: deepseek-v4-pro
        display_name: DeepSeek V4 Pro
        provider: anthropic
        base_url: https://api.deepseek.com/anthropic
        api_key: "{{ deepseek_api_key }}"

The whole read-modify-write cycle holds an exclusive advisory lock on the
sibling ``<name>.lock`` file, so cooperative processes on the same host take
turns instead of losing each other's updates. The lock survives the atomic
replacement write, but it does not protect files shared over NFS, or writers
that ignore it.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
        ConfigurationMapping,
        ConfigurationValue,
    )


from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.model_ops import (
    CustomModelOptions as CustomModelOptions,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.model_ops import (
    _update_custom_models as _update_custom_models,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.model_ops import (
    model_index as model_index,
)

# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)


DOCUMENTATION = r"""
---
module: factory_droid_model
short_description: Manage Factory Droid custom models
version_added: "1.0.0"
description:
  - Manage Factory Droid BYOK custom model entries in C(~/.factory/settings.json) or a
    supplied JSON path.
  - Entries are keyed by their C(model) value inside the C(customModels) list.
options:
  model:
    description:
      - Model identifier passed to Factory Droid.
    type: str
    required: true
  state:
    description:
      - Whether the custom model entry should exist.
    type: str
    choices: [present, absent]
    default: present
  path:
    description:
      - Exact Factory Droid settings JSON path to manage.
    type: path
    default: ~/.factory/settings.json
  display_name:
    description:
      - Human-readable model label shown by Droid.
    type: str
  provider:
    description:
      - Provider compatibility mode.
    type: str
    choices: [anthropic, openai]
    default: anthropic
  base_url:
    description:
      - Provider base URL for the custom model.
    type: str
  api_key:
    description:
      - API key for the custom model provider.
    type: str
  max_output_tokens:
    description:
      - Optional maximum output token setting.
    type: int
  extra:
    description:
      - Additional raw keys to merge into the custom model definition.
    type: dict
    default: {}
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Configure DeepSeek V4 Pro through the Anthropic-compatible endpoint
  df12.agent_configs.factory_droid_model:
    model: deepseek-v4-pro
    display_name: DeepSeek V4 Pro
    provider: anthropic
    base_url: https://api.deepseek.com/anthropic
    api_key: "{{ deepseek_api_key }}"

- name: Remove a custom Droid model
  df12.agent_configs.factory_droid_model:
    model: deepseek-v4-pro
    state: absent
"""

RETURN = r"""
path:
  description: Managed Factory Droid settings path.
  returned: always
  type: str
custom_model:
  description: Effective custom model definition.
  returned: when state == 'present'
  type: dict
"""


class FactoryDroidModelParams(typ.TypedDict):
    """Custom model parameters read by this module's pure helpers.

    ``model`` is validated rather than assumed, so it is optional here and
    ``validate_custom_model_params`` reports it beside the other required
    fields.  The rest are optional because the module's ``argument_spec``
    gives them no default and the builder drops unset values.  ``extra`` stays
    an open mapping: operators choose the keys provider endpoints need.
    """

    model: typ.NotRequired[str | None]
    display_name: typ.NotRequired[str | None]
    provider: typ.NotRequired[str | None]
    base_url: typ.NotRequired[str | None]
    api_key: typ.NotRequired[str | None]
    max_output_tokens: typ.NotRequired[int | None]
    extra: typ.NotRequired[ConfigurationMapping | None]


def validate_custom_model_params(params: FactoryDroidModelParams) -> None:
    """Validate the parameters needed to build a custom model definition.

    Parameters
    ----------
    params : FactoryDroidModelParams
        Custom model parameters describing the model.

    Raises
    ------
    ValueError
        If ``model``, ``display_name``, ``base_url``, or ``api_key`` is
        missing, or supplies no value beyond whitespace.

    Examples
    --------
    A custom model naming all four required values is accepted::

        validate_custom_model_params(
            {
                "model": "claude-opus-5",
                "display_name": "Opus 5",
                "base_url": "https://api.example.com",
                "api_key": "sk-example",
            }
        )

    A required value of whitespace alone is reported by name::

        validate_custom_model_params(
            {
                "model": "claude-opus-5",
                "display_name": "Opus 5",
                "base_url": "https://api.example.com",
                "api_key": "   ",
            }
        )
    """
    missing = [
        name
        for name in ("model", "display_name", "base_url", "api_key")
        if not (params.get(name) or "").strip()
    ]
    if missing:
        msg = f"{', '.join(sorted(missing))} required when state=present"
        raise ValueError(msg)


def build_custom_model(params: FactoryDroidModelParams) -> ConfigurationMapping:
    """Build a Factory Droid custom model definition from plain parameters.

    Parameters
    ----------
    params : FactoryDroidModelParams
        Custom model parameters describing the model.

    Returns
    -------
    ConfigurationMapping
        Effective custom model definition with ``None`` values removed.
    """
    validate_custom_model_params(params)
    desired: ConfigurationMapping = {
        "model": params["model"],
        "displayName": params.get("display_name"),
        "baseUrl": params.get("base_url"),
        "apiKey": params.get("api_key"),
        "provider": params.get("provider"),
        "maxOutputTokens": params.get("max_output_tokens"),
    }
    desired.update(params.get("extra") or {})
    return _agent_config_common.clean_dict(desired)


def validate_custom_models_document(
    data: object, path: str
) -> list[ConfigurationValue]:
    """Return the ``customModels`` list of a parsed Factory Droid settings file.

    Parameters
    ----------
    data : object
        Parsed JSON document loaded from ``path``.
    path : str
        Path the document was loaded from, quoted in error messages.

    Returns
    -------
    list[ConfigurationValue]
        The document's ``customModels`` list, or a new empty list when the
        document has none.  ``data`` is not modified, so a caller that has to
        persist an empty list attaches the returned object itself.

    Raises
    ------
    TypeError
        If the JSON root is not an object, or if ``customModels`` is not a
        list.
    """
    if not isinstance(data, dict):
        msg = f"Expected JSON object in {path}"
        raise TypeError(msg)
    custom_models = data.get("customModels", [])
    if not isinstance(custom_models, list):
        msg = f"Expected 'customModels' to be a list in {path}"
        raise TypeError(msg)
    return custom_models


def manage_custom_model(
    module: AnsibleModule,
    path: str,
    **options: typ.Unpack[CustomModelOptions],
) -> tuple[bool, ConfigurationMapping, ConfigurationMapping | None]:
    """Create, update, or remove a Factory Droid custom model entry.

    Returns
    -------
    tuple[bool, dict[str, Any], dict[str, Any] | None]
        Changed flag, resulting document, and effective model entry.

    Notes
    -----
    A malformed settings file fails the module through
    ``load_json_file_or_fail``, which names the offending path in the message.
    """
    path = _agent_config_common.expand_path(path)
    if _agent_config_common.absent_state_skips_transaction(
        module, path, state=options["state"]
    ):
        return False, {}, None
    with _agent_config_common.module_file_lock(module, path):
        loaded = _agent_config_common.load_json_file_or_fail(module, path, default={})
        custom_models = validate_custom_models_document(loaded, path)
        # ``validate_custom_models_document`` raises unless the document it was
        # handed is a JSON object, so the mapping below is the one it checked.
        data = typ.cast("ConfigurationMapping", loaded)
        data["customModels"] = custom_models

        model = options["model"]
        state = options["state"]
        changed, effective = _update_custom_models(custom_models, options)

        if changed:
            if module.check_mode:
                _agent_config_common.log_operation(
                    module,
                    "factory_droid_model",
                    path=path,
                    model=model,
                    state=state,
                    changed=True,
                    check_mode=True,
                )
                return True, data, effective
            _agent_config_common.write_json_if_changed(module, path, data)

        _agent_config_common.log_operation(
            module,
            "factory_droid_model",
            path=path,
            model=model,
            state=state,
            changed=changed,
        )
        return changed, data, effective


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            "model": {"type": "str", "required": True},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "path": {"type": "path", "default": "~/.factory/settings.json"},
            "display_name": {"type": "str"},
            "provider": {
                "type": "str",
                "choices": ["anthropic", "openai"],
                "default": "anthropic",
            },
            "base_url": {"type": "str"},
            "api_key": {"type": "str", "no_log": True},
            "max_output_tokens": {"type": "int"},
            "extra": {"type": "dict", "default": {}},
        },
        supports_check_mode=True,
    )

    params = typ.cast("FactoryDroidModelParams", module.params)
    desired: ConfigurationMapping | None = None
    if module.params["state"] == "present":
        try:
            desired = build_custom_model(params)
        except ValueError as exc:
            module.fail_json(msg=str(exc))

    try:
        changed, _, effective = manage_custom_model(
            module=module,
            path=module.params["path"],
            model=module.params["model"],
            desired=desired,
            state=module.params["state"],
        )
    except (TypeError, ValueError) as exc:
        module.fail_json(msg=str(exc))

    result = {
        "changed": changed,
        "path": _agent_config_common.expand_path(module.params["path"]),
        "model": module.params["model"],
    }
    if module.params["state"] == "present" and effective:
        redacted = (
            {**effective, "apiKey": "REDACTED"} if "apiKey" in effective else effective
        )
        result["custom_model"] = redacted

    module.exit_json(**result)


if __name__ == "__main__":
    main()
