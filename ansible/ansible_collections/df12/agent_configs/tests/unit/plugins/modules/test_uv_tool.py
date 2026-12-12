"""Test uv tool output parsing and module failure contracts."""

from __future__ import annotations

import json

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.plugins.modules import uv_tool
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
    set_module_args,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    binary_common,
    uv_package_state,
)


class _FakeModule:
    """Minimal Ansible module stub for unit tests that bypass AnsibleModule."""

    def get_bin_path(self, value: str, *, required: bool = False) -> None:
        """Pretend that no executable can be resolved from PATH."""

    def fail_json(self, **kwargs: object) -> None:
        """Raise a module failure exception with Ansible-style payload data."""
        kwargs["failed"] = True
        raise AnsibleFailJsonError(kwargs)


def test_uv_tool_parses_tool_list(monkeypatch: pytest.MonkeyPatch) -> None:
    """Parse valid entries from uv tool list output while ignoring noise."""
    monkeypatch.setattr(
        uv_package_state,
        "run",
        lambda module, cmd: (
            0,
            "ruff v0.14.0\nbad line\nnixie v0.1.0 (from git)\n",
            "",
        ),
    )

    assert_equal(
        uv_tool.read_installed_tools(_FakeModule(), "/usr/bin/uv"),
        {
            "ruff": "0.14.0",
            "nixie": "0.1.0",
        },
        "uv_tool should parse installed tool list",
    )


def test_uv_tool_fails_when_tool_list_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Surface command details when uv tool list fails."""
    logs: list[str] = []
    monkeypatch.setattr(
        basic.AnsibleModule,
        "log",
        lambda self, msg, **_kwargs: logs.append(msg),
    )
    monkeypatch.setattr(uv_tool, "resolve_binary", lambda value: "/usr/bin/uv")
    monkeypatch.setattr(uv_package_state, "run", lambda module, cmd: (1, "", "boom"))
    set_module_args({"name": "ruff"})

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool.main()

    assert_equal(
        exc.value.args[0]["cmd"],
        ["/usr/bin/uv", "tool", "list"],
        "uv_tool should report failed tool-list command",
    )
    assert_equal(exc.value.args[0]["stderr"], "boom", "uv_tool should surface stderr")
    uv_tool_logs = [entry for entry in logs if entry.startswith("{")]
    assert uv_tool_logs, "uv_tool should emit a structured list failure log"
    failure_log = json.loads(uv_tool_logs[-1])
    assert failure_log["operation"] == "uv_tool", (
        "uv_tool should log list failures with the uv_tool operation"
    )
    assert failure_log["action"] == "list_failed", (
        "uv_tool should log list failures with the list_failed action"
    )
    assert failure_log["error"] == exc.value.args[0]["msg"], (
        "uv_tool should log the module failure message"
    )
    assert failure_log["rc"] == 1, "uv_tool should log the failed list rc"
    for diagnostic_field in ("cmd", "stdout", "stderr"):
        assert diagnostic_field not in failure_log, (
            f"uv_tool should redact {diagnostic_field} from default failure logs"
        )


def test_uv_tool_fails_when_binary_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail the module when the configured uv executable cannot be found."""
    logs: list[str] = []
    monkeypatch.setattr(
        basic.AnsibleModule,
        "log",
        lambda self, msg, **_kwargs: logs.append(msg),
    )
    monkeypatch.setattr(
        binary_common.shutil,
        "which",
        lambda value: None,
    )
    set_module_args({"name": "ruff", "uv_path": "uv"})

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool.main()

    assert "Could not find executable" in exc.value.args[0]["msg"], (
        "expected exc.value.args[0]['msg'] to contain 'Could not find executable'"
    )
    uv_tool_logs = [entry for entry in logs if entry.startswith("{")]
    assert uv_tool_logs, "uv_tool should emit a structured resolve failure log"
    failure_log = json.loads(uv_tool_logs[-1])
    assert failure_log["operation"] == "uv_tool", (
        "uv_tool should log resolve failures with the uv_tool operation"
    )
    assert failure_log["action"] == "resolve_failed", (
        "uv_tool should log resolve failures with the resolve_failed action"
    )
    assert failure_log["error"] == exc.value.args[0]["msg"], (
        "uv_tool should log the module failure message"
    )
    assert failure_log["uv_path"] == "uv", "uv_tool should log the unresolved uv path"


@pytest.mark.parametrize(
    ("installed_tools", "module_args", "error_msg"),
    [
        pytest.param(
            {},
            {"state": "present", "name": "ruff"},
            "install error",
            id="install_fails",
        ),
        pytest.param(
            {"ruff": "0.14.0"},
            {"state": "absent", "name": "ruff"},
            "uninstall error",
            id="uninstall_fails",
        ),
    ],
)
def test_uv_tool_fails_when_operation_fails(
    monkeypatch: pytest.MonkeyPatch,
    installed_tools: dict[str, str],
    module_args: dict[str, str],
    error_msg: str,
) -> None:
    """Surface stderr when uv install or uninstall commands fail."""
    logs: list[str] = []
    monkeypatch.setattr(
        basic.AnsibleModule,
        "log",
        lambda self, msg, **_kwargs: logs.append(msg),
    )
    monkeypatch.setattr(uv_tool, "resolve_binary", lambda value: "/usr/bin/uv")
    monkeypatch.setattr(
        uv_package_state, "read_installed_tools", lambda module, uv_bin: installed_tools
    )
    monkeypatch.setattr(uv_package_state, "run", lambda module, cmd: (1, "", error_msg))
    set_module_args(module_args)

    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool.main()

    assert exc.value.args[0]["stderr"] == error_msg, (
        "expected exc.value.args[0]['stderr'] to equal error_msg"
    )
    uv_tool_logs = [entry for entry in logs if entry.startswith("{")]
    assert uv_tool_logs, "uv_tool should emit a structured failure log entry"
    failure_log = json.loads(uv_tool_logs[-1])
    assert failure_log["error"] == exc.value.args[0]["msg"], (
        "uv_tool should log the module failure message"
    )
    for diagnostic_field in ("cmd", "stdout", "stderr"):
        assert diagnostic_field not in failure_log, (
            f"uv_tool should redact {diagnostic_field} from default failure logs"
        )
