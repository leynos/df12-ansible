"""Exercise Factory Droid custom-model construction directly.

These tests cover required-field validation and the mapping of a minimal
custom-model configuration into Factory Droid's key names.  ``build_custom_model``
accepts a plain parameter mapping and raises ``ValueError``, so no
``AnsibleModule`` instance or stand-in is constructed.  Pytest checks the exact
validation message and the returned model mapping.  Run this focused module
with ``uv run pytest -q
ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_factory_droid_model_unit.py``.
"""

from __future__ import annotations

import re
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.modules.factory_droid_model import (
    build_custom_model,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.modules.factory_droid_model import (
        FactoryDroidModelParams,
    )


@pytest.mark.parametrize(
    ("params", "expected_message"),
    [
        pytest.param(
            {
                "model": "gpt-4.1",
                "base_url": "https://models.example.test/v1",
                "api_key": "test-key",
            },
            "display_name required when state=present",
            id="display-name",
        ),
        pytest.param(
            {
                "model": "gpt-4.1",
                "display_name": "GPT-4.1",
                "api_key": "test-key",
            },
            "base_url required when state=present",
            id="base-url",
        ),
        pytest.param(
            {
                "model": "gpt-4.1",
                "display_name": "GPT-4.1",
                "base_url": "https://models.example.test/v1",
            },
            "api_key required when state=present",
            id="api-key",
        ),
        pytest.param(
            {"model": "gpt-4.1", "display_name": "GPT-4.1"},
            "api_key, base_url required when state=present",
            id="multiple-fields-sorted",
        ),
    ],
)
def test_build_custom_model_reports_missing_required_fields(
    params: FactoryDroidModelParams, expected_message: str
) -> None:
    """Report exact validation for each missing required model field.

    Parameters
    ----------
    params : FactoryDroidModelParams
        Module parameters with one or more required present-state fields
        omitted.
    expected_message : str
        Exact sorted validation message expected from the raised error.

    Asserted behaviour
    ------------------
    The builder raises ``ValueError`` whose message is exactly
    ``expected_message``.
    """
    with pytest.raises(ValueError, match=f"^{re.escape(expected_message)}$"):
        build_custom_model(params)


def test_build_custom_model_returns_minimal_custom_model() -> None:
    """Map a minimal custom-model configuration to Factory Droid keys.

    Expected behaviour
    ------------------
    The helper returns a mapping with the supplied model, display name, base
    URL, and API key under Factory Droid's camel-case field names.
    """
    params: FactoryDroidModelParams = {
        "model": "gpt-4.1",
        "display_name": "GPT-4.1",
        "base_url": "https://models.example.test/v1",
        "api_key": "test-key",
    }

    expected_model = {
        "model": "gpt-4.1",
        "displayName": "GPT-4.1",
        "baseUrl": "https://models.example.test/v1",
        "apiKey": "test-key",
    }
    assert build_custom_model(params) == expected_model, (
        "minimal Factory Droid model definition changed"
    )
