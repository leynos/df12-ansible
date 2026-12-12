"""Test uv tool check-mode plans and structured result logs."""

from __future__ import annotations

import json

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.plugins.modules import uv_tool
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    assert_is,
    run_module,
)
from ansible_collections.df12.packaging.plugins.module_utils import uv_package_state


def test_uv_tool_check_mode_installs_with_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Build the expected install command in check mode without running uv."""
    monkeypatch.setattr(uv_tool, "resolve_binary", lambda value: "/usr/bin/uv")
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
            "with_executables_from": ["ansible-core,ansible-lint"],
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
            "ansible-core,ansible-lint",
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
    monkeypatch.setattr(uv_tool, "resolve_binary", lambda value: "/usr/bin/uv")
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


def test_uv_tool_check_mode_uninstalls_existing_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Build the expected uninstall command in check mode without running uv."""
    monkeypatch.setattr(uv_tool, "resolve_binary", lambda value: "/usr/bin/uv")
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
    monkeypatch.setattr(uv_tool, "resolve_binary", lambda value: "/usr/bin/uv")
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
    monkeypatch.setattr(uv_tool, "resolve_binary", lambda value: "/usr/bin/uv")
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
