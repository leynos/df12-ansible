"""Pure provider-definition contracts independent of the Ansible adapter."""

from __future__ import annotations

import typing as typ
from copy import deepcopy

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    goose_provider_definition,
)

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


def test_provider_omits_unsupplied_optional_fields() -> None:
    """A name alone produces the minimal native provider document."""
    assert goose_provider_definition.build_provider_definition({"name": "local"}) == {
        "name": "local",
        "models": [],
    }, "a name-only provider should omit unsupplied optional fields"


def test_provider_retains_model_limits_and_false_options(
    snapshot: SnapshotAssertion,
) -> None:
    """Cleaning omits absent limits while retaining zero and false values."""
    result = goose_provider_definition.build_provider_definition({
        "name": "local",
        "models": [
            {"name": "large", "context_limit": 131072, "ignored": "metadata"},
            {"name": "unknown", "context_limit": None},
            {"name": "zero", "context_limit": 0},
        ],
        "supports_streaming": False,
        "requires_auth": False,
    })

    assert result == snapshot, "The native provider shape must remain stable"
    assert result["supports_streaming"] is False, "False capabilities must survive"
    assert result["requires_auth"] is False, "False authentication flags must survive"
    models = result["models"]
    assert isinstance(models, list), "Models must remain a native list"
    assert len(models) == 3, "Cleaning must retain every named model"
    assert models[0]["context_limit"] == 131072, "Known limits must survive cleaning"
    assert "context_limit" not in models[1], "Unknown limits must be omitted"
    assert models[2]["context_limit"] == 0, "Zero limits must survive cleaning"
    assert all("ignored" not in item for item in models), "Model extras must be omitted"


def test_provider_preserves_unmanaged_extra_fields(snapshot: SnapshotAssertion) -> None:
    """Provider-specific extras survive without mutating the supplied mapping."""
    params: goose_provider_definition.ProviderDefinitionParams = {
        "name": "local",
        "extra": {"timeout": 60, "custom": {"nested": ["value"]}, "optional": None},
    }
    original = deepcopy(params)

    result = goose_provider_definition.build_provider_definition(params)
    assert result == snapshot, "Provider-specific extra fields must remain stable"
    assert result["timeout"] == 60, "Unmanaged numeric fields must survive cleaning"
    assert "optional" in result, "Unmanaged optional fields must remain present"
    assert result["optional"] is None, "Unmanaged null values must survive cleaning"
    assert params == original, (
        "building the provider document should not mutate the input mapping"
    )


@pytest.mark.parametrize(
    "managed_key",
    [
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
    ],
)
def test_provider_rejects_extra_overrides_of_managed_fields(managed_key: str) -> None:
    """Each adapter-managed field remains protected even when unspecified."""
    with pytest.raises(
        ValueError,
        match=f"^extra cannot override managed provider fields: {managed_key}$",
    ):
        goose_provider_definition.build_provider_definition({
            "name": "local",
            "extra": {managed_key: "override"},
        })
