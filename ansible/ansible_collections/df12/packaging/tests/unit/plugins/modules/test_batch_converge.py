"""Test the shared single-item capture used by every batched package module."""

from __future__ import annotations

import typing as typ

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.packaging.plugins.module_utils import batch_converge
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    set_module_args,
)


@pytest.fixture
def module() -> basic.AnsibleModule:
    """Return a real module so the class-level exit methods are in play."""
    set_module_args({})
    return basic.AnsibleModule(argument_spec={})


def test_exit_is_captured_and_the_real_methods_are_restored(
    module: basic.AnsibleModule,
) -> None:
    """Return the exit payload, then leave the module's own exits in place."""
    before = (module.exit_json, module.fail_json)

    payload = batch_converge.converge_item(
        module, lambda: module.exit_json(changed=True, name="x")
    )

    assert_equal(payload, {"changed": True, "name": "x"}, "the exit payload")
    assert_equal((module.exit_json, module.fail_json), before, "methods restored")
    assert_equal(
        "exit_json" in vars(module), False, "no instance override is left behind"
    )


def test_failure_carries_a_positional_message_and_restores_the_methods(
    module: basic.AnsibleModule,
) -> None:
    """Capture ``fail_json(msg, ...)`` whichever way the message is passed."""
    with pytest.raises(batch_converge.ItemFailed) as exc:
        batch_converge.converge_item(module, lambda: module.fail_json("boom", rc=3))

    assert_equal(exc.value.payload, {"msg": "boom", "rc": 3}, "the failure payload")
    assert_equal("fail_json" in vars(module), False, "methods restored on failure")


def test_a_convergence_that_never_exits_is_a_failure(
    module: basic.AnsibleModule,
) -> None:
    """Treat a convergence that returns without a result as failed."""
    with pytest.raises(batch_converge.ItemFailed) as exc:
        batch_converge.converge_item(module, lambda: None)

    assert "without reporting a result" in typ.cast("str", exc.value.payload["msg"]), (
        "the missing result is named"
    )


def test_unexpected_exception_still_restores_the_methods(
    module: basic.AnsibleModule,
) -> None:
    """Restore the module's own exits even when an item raises unexpectedly."""
    before = (module.exit_json, module.fail_json)

    def explode() -> None:
        """Fail in a way the single-item path never reports."""
        message = "unexpected"
        raise RuntimeError(message)

    with pytest.raises(RuntimeError):
        batch_converge.converge_item(module, explode)

    assert_equal((module.exit_json, module.fail_json), before, "methods restored")
    assert_equal("exit_json" in vars(module), False, "no override is left behind")
