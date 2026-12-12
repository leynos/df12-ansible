"""Tests for the structured log_operation module wrapper.

The module lets Ansible roles emit the same structured operation records as the
custom ``agent_configs`` modules without duplicating logging code in YAML. These
tests run the wrapper in process and assert that it delegates to
``agent_config_common.log_operation`` while rejecting fields that would collide
with managed payload keys.
"""

import json

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.plugins.modules import log_operation
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_module_runner import run_module


def test_log_operation_module_emits_structured_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """log_operation emits structured fields through Ansible module logging."""
    logs: list[str] = []

    def capture_log(
        _module: basic.AnsibleModule,
        message: str,
        *args: object,
        **kwargs: object,
    ) -> None:
        """Capture Ansible module log messages for assertion."""
        logs.append(message)

    monkeypatch.setattr(basic.AnsibleModule, "log", capture_log)
    result = run_module(
        log_operation,
        {
            "operation": "install_python_dependencies",
            "action": "package",
            "fields": {
                "desired_packages": ["python3-pyyaml"],
                "message": "installed",
                "status": "installed",
            },
        },
    )
    expected_result = {
        "changed": False,
        "operation": "install_python_dependencies",
        "action": "package",
        "fields": {
            "desired_packages": ["python3-pyyaml"],
            "message": "installed",
            "status": "installed",
        },
    }

    assert result == expected_result, "Assertion condition failed"
    expected_log_payload = [
        {
            "operation": "install_python_dependencies",
            "action": "package",
            "desired_packages": ["python3-pyyaml"],
            "message": "installed",
            "status": "installed",
        }
    ]
    assert [
        json.loads(message) for message in logs if message.startswith("{")
    ] == expected_log_payload, "Assertion condition failed"


def test_log_operation_module_rejects_reserved_field_keys() -> None:
    """log_operation rejects fields that would override managed keys."""
    module_test_utils.set_module_args({
        "operation": "install_python_dependencies",
        "action": "package",
        "fields": {
            "action": "override",
            "operation": "override",
            "status": "installed",
        },
    })

    with pytest.raises(module_test_utils.AnsibleFailJsonError) as exc:
        log_operation.main()

    payload = exc.value.args[0]
    assert payload["msg"] == (
        "fields cannot contain reserved log_operation keys: action, operation"
    ), "Assertion condition failed"
