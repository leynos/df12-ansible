"""Property tests for Factory Droid custom model management invariants.

Purpose
-------
Exercise idempotency, keyed replacement, and structural preservation for the
custom model JSON management utility across generated model configurations.

Utility
-------
These properties cover combinations of model fields that fixed examples may
miss while keeping the tests focused on the module utility's data contract.

Invocation
----------
Run this module with pytest from the repository root, for example:
``pytest ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_manage_custom_model_properties.py``.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_mapping,
)
from ansible_collections.df12.agent_configs.plugins.modules.factory_droid_model import (
    manage_custom_model,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule
    from hypothesis.strategies import SearchStrategy

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (
        ConfigurationMapping,
    )

SAFE_TEXT: SearchStrategy[str] = st.text(
    alphabet=st.characters(
        whitelist_categories=("Ll", "Lu", "Nd"),
        whitelist_characters=" -_",
    ),
    min_size=1,
    max_size=20,
)
MODEL_ID_STRATEGY: SearchStrategy[str] = SAFE_TEXT.map(
    lambda value: f"model-{value.replace(' ', '-')}"
).filter(bool)
DISPLAY_NAME_STRATEGY: SearchStrategy[str] = SAFE_TEXT
BASE_URL_STRATEGY: SearchStrategy[str] = SAFE_TEXT.map(
    lambda value: f"https://{value}.example.test/v1"
)
API_KEY_STRATEGY: SearchStrategy[str] = SAFE_TEXT
PROVIDER_STRATEGY: SearchStrategy[str] = st.sampled_from(["anthropic", "openai"])
MAX_OUTPUT_TOKENS_STRATEGY: SearchStrategy[int | None] = st.none() | st.integers(
    min_value=1, max_value=100_000
)
MODEL_CONFIG_STRATEGY: SearchStrategy[ConfigurationMapping] = st.fixed_dictionaries({
    "model": MODEL_ID_STRATEGY,
    "displayName": DISPLAY_NAME_STRATEGY,
    "baseUrl": BASE_URL_STRATEGY,
    "apiKey": API_KEY_STRATEGY,
    "provider": PROVIDER_STRATEGY,
    "maxOutputTokens": MAX_OUTPUT_TOKENS_STRATEGY,
}).map(config_mapping.clean_dict)


def _write_custom_models(
    module: AnsibleModule, path: Path, models: list[ConfigurationMapping]
) -> None:
    """Write generated custom model configurations."""
    for model_config in models:
        changed, _, _ = manage_custom_model(
            module,
            str(path),
            model=str(model_config["model"]),
            desired=model_config,
            state="present",
        )
        assert changed is True, "each generated custom model must be inserted"


# These functional atomic-file-I/O properties are not latency benchmarks.
@given(MODEL_CONFIG_STRATEGY)
@settings(
    max_examples=50,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_manage_custom_model_is_idempotent(
    tmp_path: Path, desired: ConfigurationMapping
) -> None:
    """Verify applying one model configuration twice is idempotent.

    Parameters
    ----------
    tmp_path : Path
        Pytest-provided temporary directory for the generated settings file.
    desired : ConfigurationMapping
        Hypothesis-generated model configuration to apply twice.

    Notes
    -----
    The second application must report no change, return the same data, and
    preserve the file bytes produced by the first application.
    """
    path = tmp_path / "settings.json"
    path.unlink(missing_ok=True)
    # The minimal double supplies check_mode and fail_json used at this concrete
    # Ansible boundary; the cast retains the production caller annotation.
    module = typ.cast("AnsibleModule", FakeModule(check_mode=False))
    model = str(desired["model"])

    changed, initial_data, _ = manage_custom_model(
        module, str(path), model=model, desired=desired, state="present"
    )
    assert changed is True, "the initial custom model insertion must change the file"
    initial_content = path.read_bytes()

    changed, rerun_data, _ = manage_custom_model(
        module, str(path), model=model, desired=desired, state="present"
    )

    assert changed is False, "an identical custom model insertion must be idempotent"
    assert rerun_data == initial_data, (
        "an idempotent custom model insertion must return identical data"
    )
    assert path.read_bytes() == initial_content, (
        "an idempotent custom model insertion must preserve file content"
    )


@given(MODEL_CONFIG_STRATEGY)
@settings(
    max_examples=50,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_manage_custom_model_replaces_duplicate_model_key(
    tmp_path: Path, original: ConfigurationMapping
) -> None:
    """Verify a duplicate model identifier replaces its existing entry.

    Parameters
    ----------
    tmp_path : Path
        Pytest-provided temporary directory for the generated settings file.
    original : ConfigurationMapping
        Hypothesis-generated model configuration that supplies the identifier.

    Notes
    -----
    Updating another field for the same identifier must leave exactly one
    entry, containing the updated configuration.
    """
    path = tmp_path / "settings.json"
    path.unlink(missing_ok=True)
    module = typ.cast("AnsibleModule", FakeModule(check_mode=False))
    model = str(original["model"])
    updated = {**original, "displayName": f"{original['displayName']} updated"}

    changed, _, _ = manage_custom_model(
        module, str(path), model=model, desired=original, state="present"
    )
    assert changed is True, "the initial custom model insertion must change the file"

    changed, _, _ = manage_custom_model(
        module, str(path), model=model, desired=updated, state="present"
    )

    assert changed is True, "updating an existing model id must change the file"
    persisted_models = json.loads(path.read_text())["customModels"]
    assert len(persisted_models) == 1, (
        "a duplicate model id must not append a second custom model"
    )
    assert persisted_models[0] == updated, (
        "a duplicate model id must replace the existing model configuration"
    )


@given(
    data=st.data(),
    models=st.lists(
        MODEL_CONFIG_STRATEGY,
        min_size=2,
        max_size=6,
        # Every model id comes from the text strategy, so ``str`` is the
        # identity here and gives ``unique_by`` the hashable key it requires;
        # the mapping alias's value type is wider than the generator's values.
        unique_by=lambda model: str(model["model"]),
    ),
)
@settings(
    max_examples=50,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_manage_custom_model_preserves_unrelated_models(
    tmp_path: Path,
    data: st.DataObject,
    models: list[ConfigurationMapping],
) -> None:
    """Verify removing or inserting one model preserves unrelated models.

    Parameters
    ----------
    tmp_path : Path
        Pytest-provided temporary directory for generated settings files.
    data : st.DataObject
        Hypothesis data object used to select the model removed from the list.
    models : list[ConfigurationMapping]
        Distinct Hypothesis-generated model configurations to preserve.

    Notes
    -----
    Both removal and insertion must retain every unrelated model configuration
    and its existing order in the persisted list.
    """
    module = typ.cast("AnsibleModule", FakeModule(check_mode=False))
    removed = data.draw(st.sampled_from(models))
    removed_model = str(removed["model"])
    remaining_models = [model for model in models if model["model"] != removed_model]

    removal_path = tmp_path / "remove-settings.json"
    removal_path.unlink(missing_ok=True)
    _write_custom_models(module, removal_path, models)

    changed, _, _ = manage_custom_model(
        module,
        str(removal_path),
        model=removed_model,
        desired=None,
        state="absent",
    )
    assert changed is True, "removing the selected custom model must change the file"
    assert json.loads(removal_path.read_text())["customModels"] == remaining_models, (
        "removing one custom model must preserve all remaining model values"
    )

    insertion_path = tmp_path / "insert-settings.json"
    insertion_path.unlink(missing_ok=True)
    _write_custom_models(module, insertion_path, models)
    inserted_model = "inserted-model"
    existing_models = {str(model["model"]) for model in models}
    while inserted_model in existing_models:
        inserted_model = f"{inserted_model}-extra"
    inserted_config = {**models[0], "model": inserted_model}

    changed, _, _ = manage_custom_model(
        module,
        str(insertion_path),
        model=inserted_model,
        desired=inserted_config,
        state="present",
    )
    assert changed is True, "inserting a new custom model must change the file"
    persisted_models = json.loads(insertion_path.read_text())["customModels"]
    assert persisted_models == [*models, inserted_config], (
        "inserting one custom model must preserve existing models and persist the "
        "inserted configuration"
    )
