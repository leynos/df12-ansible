"""Validate Factory Droid and Codex hook helpers without Ansible.

The custom-model validator, the hook-definition builders, and the Codex and
Factory Droid config shape checks all take plain Python values and report
problems by raising, so they can be exercised without an ``AnsibleModule``,
mock module, or Ansible fixture.  The shape checks are also queries: they read
the parsed document without modifying it, and the caller decides whether an
absent table or list is persisted.  ``main()`` is what turns these errors into
module failures, which is why the exact message and exception type are part of
the contract asserted here.

Run this focused module with ``uv run pytest -q
ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_model_hook_validation.py``.
"""

from __future__ import annotations

import re
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_hook,
    codex_cli_hook,
    factory_droid_hook,
    factory_droid_model,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_CONFIG_PATH = "~/.codex/config.toml"
_SETTINGS_PATH = "~/.factory/settings.json"
_MISSING_MODEL_FIELDS_MSG = (
    "api_key, base_url, display_name required when state=present"
)
_MISSING_ALL_MODEL_FIELDS_MSG = (
    "api_key, base_url, display_name, model required when state=present"
)
_MISSING_DISPLAY_NAME_MSG = "display_name required when state=present"
_ROOT_NOT_TABLE_MSG = f"Expected TOML root object in {_CONFIG_PATH}"
_FEATURES_NOT_TABLE_MSG = f"Expected [features] to be a table in {_CONFIG_PATH}"
_ROOT_NOT_OBJECT_MSG = f"Expected JSON object in {_SETTINGS_PATH}"
_MODELS_NOT_LIST_MSG = f"Expected 'customModels' to be a list in {_SETTINGS_PATH}"


def _exact(message: str) -> str:
    """Return an anchored regex matching ``message`` exactly."""
    return f"^{re.escape(message)}$"


# Each row is a shape check, a document that violates it, the path the document
# was read from, and the exact message the module reports for that violation.
_SHAPE_CASES = [
    pytest.param(
        codex_cli_hook.validate_hook_config_shape,
        ["features"],
        _CONFIG_PATH,
        _ROOT_NOT_TABLE_MSG,
        id="codex-root-not-table",
    ),
    pytest.param(
        codex_cli_hook.validate_hook_config_shape,
        {"features": ["hooks"]},
        _CONFIG_PATH,
        _FEATURES_NOT_TABLE_MSG,
        id="codex-features-not-table",
    ),
    pytest.param(
        factory_droid_model.validate_custom_models_document,
        ["customModels"],
        _SETTINGS_PATH,
        _ROOT_NOT_OBJECT_MSG,
        id="droid-root-not-object",
    ),
    pytest.param(
        factory_droid_model.validate_custom_models_document,
        {"customModels": {"model": "gpt-4.1"}},
        _SETTINGS_PATH,
        _MODELS_NOT_LIST_MSG,
        id="droid-models-not-list",
    ),
]


def test_validate_custom_model_params_reports_every_missing_field() -> None:
    """Report all missing required fields in one sorted message.

    Asserted behaviour
    ------------------
    ``validate_custom_model_params`` raises ``ValueError`` naming every absent
    field in sorted order rather than stopping at the first one.
    """
    params: factory_droid_model.FactoryDroidModelParams = {"model": "gpt-4.1"}

    with pytest.raises(ValueError, match=_exact(_MISSING_MODEL_FIELDS_MSG)):
        factory_droid_model.validate_custom_model_params(params)


def test_validate_custom_model_params_reports_missing_model() -> None:
    """Report a present-state definition that names no model at all.

    Asserted behaviour
    ------------------
    ``model`` is the key each entry is stored and matched under, so a
    present-state definition that omits it is rejected with the same sorted
    message as the other required fields.  Without that check the entry is
    written without a model id, because the builder drops the ``None``, and no
    later run can find it again.
    """
    params: factory_droid_model.FactoryDroidModelParams = {}

    with pytest.raises(ValueError, match=_exact(_MISSING_ALL_MODEL_FIELDS_MSG)):
        factory_droid_model.validate_custom_model_params(params)


def test_validate_custom_model_params_reports_whitespace_only_field() -> None:
    """Report a required field that holds only whitespace.

    Asserted behaviour
    ------------------
    A ``display_name`` of spaces carries no title, so
    ``validate_custom_model_params`` reports it exactly as it reports the field
    when it is absent.  A truthiness check would accept it and write a
    definition whose title renders blank, and no later run could tell the
    difference between that and an intentional empty title.
    """
    params: factory_droid_model.FactoryDroidModelParams = {
        "model": "gpt-4.1",
        "display_name": "   ",
        "base_url": "https://models.example.test/v1",
        "api_key": "test-key",
    }

    with pytest.raises(ValueError, match=_exact(_MISSING_DISPLAY_NAME_MSG)):
        factory_droid_model.validate_custom_model_params(params)


def test_validate_custom_model_params_accepts_complete_params() -> None:
    """Accept a complete custom-model definition.

    Asserted behaviour
    ------------------
    The validator returns ``None`` and raises nothing, which is the negative
    control for the failure case above: a validator that rejected every input
    would fail here.
    """
    params: factory_droid_model.FactoryDroidModelParams = {
        "model": "gpt-4.1",
        "display_name": "GPT-4.1",
        "base_url": "https://models.example.test/v1",
        "api_key": "test-key",
    }

    assert factory_droid_model.validate_custom_model_params(params) is None, (
        "a complete custom model should pass validation"
    )


def test_build_hook_definition_maps_codex_fields() -> None:
    """Map Codex CLI hook parameters onto their camel-case keys.

    Asserted behaviour
    ------------------
    ``timeout``, ``async_hook``, and ``status_message`` become ``timeout``,
    ``async``, and ``statusMessage``, and unset keys are dropped.
    """
    params: codex_cli_hook.CodexCliHookParams = {
        "command": "/srv/repo/.codex/hooks/stop.sh",
        "timeout": 30,
        "async_hook": False,
        "status_message": "Running repository checks",
    }

    expected = {
        "type": "command",
        "command": "/srv/repo/.codex/hooks/stop.sh",
        "timeout": 30,
        "async": False,
        "statusMessage": "Running repository checks",
    }
    assert codex_cli_hook.build_hook_definition(params) == expected, (
        "Codex CLI hook definition changed"
    )


def test_build_hook_definition_merges_codex_extras() -> None:
    """Merge operator-supplied extras over the managed Codex hook keys.

    Asserted behaviour
    ------------------
    ``extra`` values are added to the definition and override a managed key
    with the same name.
    """
    params: codex_cli_hook.CodexCliHookParams = {
        "command": "/srv/repo/.codex/hooks/stop.sh",
        "extra": {"statusMessage": "From extras", "shell": "bash"},
    }

    expected = {
        "type": "command",
        "command": "/srv/repo/.codex/hooks/stop.sh",
        "statusMessage": "From extras",
        "shell": "bash",
    }
    assert codex_cli_hook.build_hook_definition(params) == expected, (
        "Codex CLI hook extras should override managed keys"
    )


def test_build_hook_definition_maps_factory_droid_fields() -> None:
    """Map Factory Droid hook parameters onto their definition keys.

    Asserted behaviour
    ------------------
    The definition is a command hook carrying the supplied command and any
    operator-supplied extras.
    """
    params: factory_droid_hook.FactoryDroidHookParams = {
        "command": "/srv/repo/.factory/hooks/post-edit.sh",
        "extra": {"timeout": 5},
    }

    expected = {
        "type": "command",
        "command": "/srv/repo/.factory/hooks/post-edit.sh",
        "timeout": 5,
    }
    assert factory_droid_hook.build_hook_definition(params) == expected, (
        "Factory Droid hook definition changed"
    )


def test_build_hook_definition_maps_claude_code_fields() -> None:
    """Map Claude Code hook parameters onto their definition keys.

    Asserted behaviour
    ------------------
    ``if_condition`` becomes the hook's ``if`` key and ``async_`` satisfies the
    hook's ``async`` key, while unset options stay out of the definition.
    """
    params = claude_code_hook._as_params({
        "command": "/srv/repo/.claude/hooks/format.sh",
        "timeout": 30,
        "async": True,
        "if_condition": "Edit",
    })

    expected = {
        "type": "command",
        "command": "/srv/repo/.claude/hooks/format.sh",
        "timeout": 30,
        "async": True,
        "if": "Edit",
    }
    assert claude_code_hook.build_hook_definition(params) == expected, (
        "Claude Code hook definition changed"
    )


def test_build_hook_definition_merges_claude_code_extras() -> None:
    """Operator extras override the managed Claude Code hook keys.

    Asserted behaviour
    ------------------
    The definition merges the ``extra`` mapping over the managed keys, so an
    operator-supplied ``timeout`` replaces the parameter value.
    """
    params = claude_code_hook._as_params({
        "command": "/srv/repo/.claude/hooks/format.sh",
        "timeout": 30,
        "extra": {"timeout": 5, "custom": "value"},
    })

    definition = claude_code_hook.build_hook_definition(params)
    assert definition["timeout"] == 5, "extras should override managed keys"
    assert definition["custom"] == "value", "extras should be carried through"
    assert "shell" not in definition, "unset options should be dropped"


@pytest.mark.parametrize(
    ("validator", "document", "path", "message"),
    _SHAPE_CASES,
)
def test_shape_checks_report_bad_documents(
    validator: cabc.Callable[[object, str], object],
    document: object,
    path: str,
    message: str,
) -> None:
    """Report a parsed document the module cannot manage.

    Parameters
    ----------
    validator : cabc.Callable[[object, str], object]
        Shape check under test.  Annotations are erased here: one table drives
        checks whose successful results differ (a features table, a models
        list), and this test asserts the failure path only.
    document : object
        Parsed document with the wrong shape.
    path : str
        Path the document was read from, quoted in the message.
    message : str
        Exact message the module reports for this violation.

    Asserted behaviour
    ------------------
    The validator raises ``TypeError`` rather than letting a malformed document
    reach the code that mutates it, and the message names the file so an
    operator can find it.
    """
    with pytest.raises(TypeError, match=_exact(message)):
        validator(document, path)


def test_validate_hook_config_shape_returns_existing_features_table() -> None:
    """Return the existing features table for mutation.

    Asserted behaviour
    ------------------
    The returned mapping is the same object stored under ``features``, so a
    caller can set the hooks flag in place.
    """
    data = {"features": {"codex_hooks": True}}

    features = codex_cli_hook.validate_hook_config_shape(data, config_path=_CONFIG_PATH)

    assert features is data["features"], (
        "the features table should be returned, not copied"
    )


def test_validate_hook_config_shape_returns_empty_table_without_mutating() -> None:
    """Return an empty features table without touching the document.

    Asserted behaviour
    ------------------
    The returned table is empty and the parsed document is left exactly as it
    was, so the shape check stays a query and the caller that has to persist a
    new ``[features]`` table attaches it itself.  This is the negative control
    for the two failure cases above.
    """
    data: dict[str, object] = {}

    features = codex_cli_hook.validate_hook_config_shape(data, config_path=_CONFIG_PATH)

    assert features == {}, "a missing features table should read as empty"
    assert "features" not in data, "the shape check should not modify the document"


def test_validate_custom_models_document_returns_empty_list_without_mutating() -> None:
    """Return an empty models list without touching the document.

    Asserted behaviour
    ------------------
    The returned list is empty and the parsed document is left exactly as it
    was, so a caller can append to the list, attach it, and write the document
    back.  This is the negative control for the two failure cases above.
    """
    data: dict[str, object] = {"other": True}

    custom_models = factory_droid_model.validate_custom_models_document(
        data, path=_SETTINGS_PATH
    )

    assert custom_models == [], "a missing models list should read as empty"
    assert data == {"other": True}, "the shape check should not modify the document"
