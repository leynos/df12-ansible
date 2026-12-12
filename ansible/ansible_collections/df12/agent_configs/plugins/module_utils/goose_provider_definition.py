"""Validate and build goose custom provider documents.

This helper owns goose model and provider definitions; file publication and
operator results remain in the module adapter.
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)

MANAGED_KEYS = frozenset({
    "name",
    "engine",
    "display_name",
    "description",
    "api_key_env",
    "base_url",
    "models",
    "headers",
    "supports_streaming",
    "requires_auth",
})


class ProviderDefinitionParams(typ.TypedDict, total=False):
    """Provider data accepted independently of Ansible module execution.

    Attributes
    ----------
    name : str
        Required native provider identifier.
    engine, display_name, description, api_key_env, base_url : str or None, optional
        Provider engine, display metadata, and connection settings.
    models : list[dict[str, object]] or None, optional
        Model mappings; only name and optional context_limit are published.
    headers : dict[str, object] or None, optional
        Request headers retained in the native provider document.
    supports_streaming, requires_auth : bool or None, optional
        Optional capabilities retained even when false.
    extra : dict[str, object] or None, optional
        Provider-specific fields that cannot replace managed fields.
    """

    name: typ.Required[str]
    engine: str | None
    display_name: str | None
    description: str | None
    api_key_env: str | None
    base_url: str | None
    models: list[dict[str, object]] | None
    headers: dict[str, object] | None
    supports_streaming: bool | None
    requires_auth: bool | None
    extra: dict[str, object] | None


def _build_models(models: list[dict[str, object]] | None) -> list[dict[str, object]]:
    """Build the cleaned model list, keeping only name and context_limit.

    Returns
    -------
    list[dict[str, object]]
        The cleaned list of model mappings containing each model name and optional
        context limit.

    Raises
    ------
    TypeError
        If a model entry is not a mapping.
    ValueError
        If a model entry has no name.
    """
    built: list[dict[str, object]] = []
    for entry in models or []:
        if not isinstance(entry, dict):
            msg = "each models entry must be a mapping"
            raise TypeError(msg)
        name = entry.get("name")
        if not name:
            msg = "each models entry requires a name"
            raise ValueError(msg)
        model = {"name": name, "context_limit": entry.get("context_limit")}
        built.append(_agent_config_common.clean_dict(model))
    return built


def build_provider_definition(params: ProviderDefinitionParams) -> dict[str, object]:
    """Build a goose custom provider definition from provider data.

    Parameters
    ----------
    params : ProviderDefinitionParams
        Provider fields, including the required name and optional models. The
        adapter supplies its validated parameters; pure callers supply mappings.

    Returns
    -------
    dict[str, object]
        The cleaned provider mapping with managed fields protected from overrides.

    Raises
    ------
    ValueError
        If extra fields attempt to replace managed provider fields.

    Notes
    -----
    Model context limits and optional provider fields are retained when supplied;
    absent values are omitted. Model shape errors propagate from the model
    builder. The caller handles persistence and error reporting.

    Examples
    --------
    >>> build_provider_definition({"name": "local"})
    {'name': 'local', 'models': []}
    """
    extra = params.get("extra") or {}
    conflicting_keys = set(extra) & MANAGED_KEYS
    if conflicting_keys:
        msg = (
            "extra cannot override managed provider fields: "
            f"{', '.join(sorted(conflicting_keys))}"
        )
        raise ValueError(msg)

    desired: dict[str, object] = {
        "name": params["name"],
        "engine": params.get("engine"),
        "display_name": params.get("display_name"),
        "description": params.get("description"),
        "api_key_env": params.get("api_key_env"),
        "base_url": params.get("base_url"),
        "models": _build_models(params.get("models")),
        "headers": params.get("headers"),
        "supports_streaming": params.get("supports_streaming"),
        "requires_auth": params.get("requires_auth"),
    }
    cleaned = _agent_config_common.clean_dict(desired)
    cleaned.update(extra)
    return cleaned
