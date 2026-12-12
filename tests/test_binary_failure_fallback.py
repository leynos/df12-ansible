"""Protect binary resolution when an embedding returns from failure reporting."""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    FakeModule,
)
from ansible_collections.df12.packaging.plugins.module_utils import package_commands

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


def test_missing_binary_never_returns_after_failure_reporting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A returning failure reporter must still terminate unavailable-binary resolution."""
    module = FakeModule()
    failures: list[dict[str, object]] = []

    def _return_after_failure(**details: object) -> None:
        """Record the failure while simulating an embedding that does not exit."""
        failures.append(details)

    monkeypatch.setattr(
        module, "get_bin_path", lambda name, required=False: None, raising=False
    )
    monkeypatch.setattr(module, "fail_json", _return_after_failure)
    with pytest.raises(SystemExit) as caught:
        package_commands.resolve_binary(
            typ.cast("AnsibleModule", module), "unavailable-binary"
        )
    assert caught.value.code == 1, (
        "Unavailable binaries must terminate with a failure status"
    )
    assert failures == [{"msg": "Could not find executable: unavailable-binary"}], (
        "Binary resolution must retain the existing Ansible diagnostic"
    )
