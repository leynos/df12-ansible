"""Test df12.packaging uv_tool module behaviour.

This module validates ``uv_tool`` parsing, idempotence, and check-mode command
construction through an in-process Ansible harness. Run it with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/packaging/tests/unit/plugins/modules/test_uv_tool.py
"""

from __future__ import annotations

import json

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.packaging.plugins.module_utils import (
    uv_package_state,
)
from ansible_collections.df12.packaging.plugins.modules import uv_tool
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    MissingBinaryModule,
    assert_equal,
    assert_is,
    run_module,
    set_module_args,
)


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
        uv_package_state.read_installed_tools(MissingBinaryModule(), "/usr/bin/uv"),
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
    monkeypatch.setattr(
        uv_package_state, "resolve_binary", lambda module, value: "/usr/bin/uv"
    )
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
        basic.AnsibleModule,
        "get_bin_path",
        lambda self, value, required=False: None,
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
    for diagnostic_field in ("cmd", "stdout", "stderr"):
        assert diagnostic_field not in failure_log, (
            f"uv_tool should redact {diagnostic_field} from default failure logs"
        )


def test_uv_tool_check_mode_installs_with_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Build the expected install command in check mode without running uv."""
    monkeypatch.setattr(
        uv_package_state, "resolve_binary", lambda module, value: "/usr/bin/uv"
    )
    monkeypatch.setattr(
        uv_package_state, "read_installed_tools", lambda module, uv_bin: {}
    )
    monkeypatch.setattr(
        uv_package_state,
        "run",
        lambda module, cmd: pytest.fail("check mode must not run uv"),
    )
    result = run_module(
        uv_tool,
        {
            "_ansible_check_mode": True,
            "name": "ruff",
            "version": "0.14.0",
            "python": "3.12",
            "with_packages": ["pytest"],
            "with_executables_from": ["ansible-core", "ansible-lint"],
            "force": True,
        },
    )
    assert_is(result["changed"], True, "uv_tool should report install change")
    assert_equal(
        result["target"], "ruff==0.14.0", "uv_tool should build versioned target"
    )
    assert_equal(
        result["cmd"],
        [
            "/usr/bin/uv",
            "tool",
            "install",
            "--force",
            "--python",
            "3.12",
            "--with",
            "pytest",
            "--with-executables-from",
            "ansible-core",
            "--with-executables-from",
            "ansible-lint",
            "ruff==0.14.0",
        ],
        "uv_tool should build install command with options",
    )


def test_uv_tool_logs_structured_install_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Emit a structured log entry before reporting a uv tool change."""
    logs: list[str] = []
    monkeypatch.setattr(
        basic.AnsibleModule,
        "log",
        lambda self, msg, **_kwargs: logs.append(msg),
    )
    monkeypatch.setattr(
        uv_package_state, "resolve_binary", lambda module, value: "/usr/bin/uv"
    )
    monkeypatch.setattr(
        uv_package_state, "read_installed_tools", lambda module, uv_bin: {}
    )
    monkeypatch.setattr(uv_package_state, "run", lambda module, cmd: (0, "", ""))

    result = run_module(uv_tool, {"name": "ruff"})

    assert result["changed"] is True, "uv_tool should report install change"
    uv_tool_logs = [entry for entry in logs if entry.startswith("{")]
    assert uv_tool_logs, "uv_tool should emit a structured log entry"
    expected_log = {
        "action": "present",
        "changed": True,
        "name": "ruff",
        "operation": "uv_tool",
        "state": "present",
        "version": None,
    }
    assert json.loads(uv_tool_logs[-1]) == expected_log, (
        "uv_tool should log the structured install result"
    )


@pytest.mark.parametrize(
    ("installed_tools", "state", "expected_stderr"),
    [
        ({}, "present", "install error"),
        ({"ruff": "0.14.0"}, "absent", "uninstall error"),
    ],
    ids=["install_fails", "uninstall_fails"],
)
def test_uv_tool_fails_when_operation_fails(
    monkeypatch: pytest.MonkeyPatch,
    installed_tools: dict[str, str],
    state: str,
    expected_stderr: str,
) -> None:
    """Surface stderr when uv install or uninstall commands fail."""
    logs: list[str] = []
    monkeypatch.setattr(
        basic.AnsibleModule,
        "log",
        lambda self, msg, **_kwargs: logs.append(msg),
    )
    monkeypatch.setattr(
        uv_package_state, "resolve_binary", lambda module, value: "/usr/bin/uv"
    )
    monkeypatch.setattr(
        uv_package_state, "read_installed_tools", lambda module, uv_bin: installed_tools
    )
    monkeypatch.setattr(
        uv_package_state, "run", lambda module, cmd: (1, "", expected_stderr)
    )
    set_module_args({"name": "ruff", "state": state})
    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_tool.main()
    operation = "install" if state == "present" else "uninstall"
    assert_equal(
        exc.value.args[0]["cmd"],
        ["/usr/bin/uv", "tool", operation, "ruff"],
        "uv_tool should report the failed operation command",
    )
    assert exc.value.args[0]["stderr"] == expected_stderr, (
        "expected exc.value.args[0]['stderr'] to equal expected_stderr"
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


def test_uv_tool_check_mode_uninstalls_existing_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Build the expected uninstall command in check mode without running uv."""
    monkeypatch.setattr(
        uv_package_state, "resolve_binary", lambda module, value: "/usr/bin/uv"
    )
    monkeypatch.setattr(
        uv_package_state,
        "read_installed_tools",
        lambda module, uv_bin: {"ruff": "0.14.0"},
    )
    monkeypatch.setattr(
        uv_package_state,
        "run",
        lambda module, cmd: pytest.fail("check mode must not run uv"),
    )
    result = run_module(
        uv_tool,
        {
            "_ansible_check_mode": True,
            "name": "ruff",
            "state": "absent",
        },
    )
    assert_is(result["changed"], True, "uv_tool should report uninstall change")
    assert_equal(
        result["cmd"],
        ["/usr/bin/uv", "tool", "uninstall", "ruff"],
        "uv_tool should build uninstall command",
    )


def test_uv_tool_absent_is_idempotent_when_tool_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Report no change when an absent uv tool is already missing."""
    monkeypatch.setattr(
        uv_package_state, "resolve_binary", lambda module, value: "/usr/bin/uv"
    )
    monkeypatch.setattr(
        uv_package_state, "read_installed_tools", lambda module, uv_bin: {}
    )
    monkeypatch.setattr(
        uv_package_state,
        "run",
        lambda module, cmd: pytest.fail("missing tool must be idempotent"),
    )
    result = run_module(
        uv_tool,
        {
            "name": "ruff",
            "state": "absent",
        },
    )
    assert_equal(
        result,
        {
            "changed": False,
            "name": "ruff",
            "state": "absent",
        },
        "uv_tool should be idempotent when tool is already absent",
    )


def test_uv_tool_uses_spec_over_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prefer an explicit package spec over a versioned name target."""
    monkeypatch.setattr(
        uv_package_state, "resolve_binary", lambda module, value: "/usr/bin/uv"
    )
    monkeypatch.setattr(
        uv_package_state, "read_installed_tools", lambda module, uv_bin: {}
    )
    monkeypatch.setattr(
        uv_package_state,
        "run",
        lambda module, cmd: pytest.fail("check mode must not run uv"),
    )
    result = run_module(
        uv_tool,
        {
            "_ansible_check_mode": True,
            "name": "nixie",
            "version": "1.2.3",
            "spec": "git+https://example.test/nixie",
        },
    )
    assert_equal(
        result["target"],
        "git+https://example.test/nixie",
        "uv_tool should prefer spec over version in target",
    )
    assert_equal(
        result["cmd"][-1],
        "git+https://example.test/nixie",
        "uv_tool should use spec as final install argument",
    )
