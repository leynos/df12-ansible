"""Fixtures for df12.buildlimits module unit tests."""

from __future__ import annotations

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules import (
    module_test_utils,
)


@pytest.fixture(autouse=True)
def patch_ansible_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``exit_json`` and ``fail_json`` raise instead of exiting."""
    monkeypatch.setattr(basic.AnsibleModule, "exit_json", module_test_utils.exit_json)
    monkeypatch.setattr(basic.AnsibleModule, "fail_json", module_test_utils.fail_json)
    monkeypatch.setattr(basic, "_ANSIBLE_ARGS", None)
