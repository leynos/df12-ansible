"""Test diagnostics preserved at the uv tool command failure boundary.

Run this focused module with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/packaging/tests/unit/plugins/modules/test_uv_tool_diagnostics.py
"""

from __future__ import annotations

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    uv_package_state,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
)


class _FakeModule:
    """Minimal Ansible module stub for tests that bypass AnsibleModule."""

    def get_bin_path(self, value: str, required: bool) -> None:
        """Pretend that no executable can be resolved from PATH."""
        pass

    def fail_json(self, **kwargs: object) -> None:
        """Raise a module failure exception with Ansible-style payload data."""
        kwargs["failed"] = True
        raise AnsibleFailJsonError(kwargs)


def test_run_or_fail_forwards_complete_failure_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preserve the command's full diagnostic bundle at the failure boundary."""
    command = ["/usr/bin/uv", "tool", "install", "ruff"]
    exit_code = 17
    stdout = "Installing ruff\n"
    stderr = "resolver failed\n"
    observed_commands: list[list[str]] = []

    def fail_run(
        _module: object,
        received_command: list[str],
    ) -> tuple[int, str, str]:
        """Return the failure diagnostics for the command under test."""
        observed_commands.append(received_command)
        return exit_code, stdout, stderr

    monkeypatch.setattr(uv_package_state, "run", fail_run)
    failure = uv_package_state.ConvergeFailure(
        action="present_failed",
        msg="Failed to install uv tool.",
        name="ruff",
        version=None,
        state="present",
    )

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_package_state.run_or_fail(_FakeModule(), command, failure=failure)

    assert_equal(
        observed_commands,
        [command],
        "run_or_fail should pass the exact command",
    )
    payload = exc.value.args[0]
    assert_equal(payload["rc"], exit_code, "run_or_fail should report the exit code")
    assert_equal(payload["stdout"], stdout, "run_or_fail should report stdout")
    assert_equal(payload["stderr"], stderr, "run_or_fail should report stderr")
    assert_equal(payload["cmd"], command, "run_or_fail should report the exact command")
