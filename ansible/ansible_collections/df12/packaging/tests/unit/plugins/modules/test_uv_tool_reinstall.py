"""Test the ``reinstall`` option of the df12.packaging uv_tool module.

``reinstall`` lets a caller replace an installed tool whose recorded source is
stale, which the version-only idempotence check cannot see. Run it with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/packaging/tests/unit/plugins/modules/test_uv_tool_reinstall.py
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    uv_package_state,
)
from ansible_collections.df12.packaging.plugins.modules import uv_tool
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    assert_is,
    run_module,
)

if typ.TYPE_CHECKING:
    import pytest

SPEC = "demo @ git+https://example.invalid/demo@" + "a" * 40
UV_BIN = "/usr/bin/uv"


def _stub_uv(
    monkeypatch: pytest.MonkeyPatch, installed: dict[str, str]
) -> list[list[str]]:
    """Fake uv resolution and inventory, returning the list of commands run."""
    commands: list[list[str]] = []

    def fake_run(_module: object, cmd: list[str]) -> tuple[int, str, str]:
        """Record the command and report a successful run."""
        commands.append(cmd)
        return 0, "", ""

    monkeypatch.setattr(
        uv_package_state, "resolve_binary", lambda _module, _value: UV_BIN
    )
    monkeypatch.setattr(
        uv_package_state, "read_installed_tools", lambda _module, _uv_bin: installed
    )
    monkeypatch.setattr(uv_package_state, "run", fake_run)
    return commands


def test_installed_tool_is_unchanged_without_reinstall(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Leave an installed tool alone when reinstall is not requested."""
    commands = _stub_uv(monkeypatch, {"demo": "1.0.0"})

    result = run_module(uv_tool, {"name": "demo", "spec": SPEC})

    assert_is(result["changed"], False, "installed tool must stay unchanged")
    assert_equal(commands, [], "an unchanged tool must not invoke uv")


def test_reinstall_replaces_installed_tool_in_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run a forced reinstall without uninstalling the tool first."""
    commands = _stub_uv(monkeypatch, {"demo": "1.0.0"})

    result = run_module(uv_tool, {"name": "demo", "spec": SPEC, "reinstall": True})

    assert_is(result["changed"], True, "reinstall must report a change")
    assert_equal(
        commands,
        [[UV_BIN, "tool", "install", "--force", "--reinstall", SPEC]],
        "reinstall must replace the tool in place, with no uninstall",
    )


def test_reinstall_check_mode_reports_command_without_running_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Report the reinstall command in check mode without invoking uv."""
    commands = _stub_uv(monkeypatch, {"demo": "1.0.0"})

    result = run_module(
        uv_tool,
        {
            "_ansible_check_mode": True,
            "name": "demo",
            "spec": SPEC,
            "reinstall": True,
        },
    )

    assert_is(result["changed"], True, "check mode must report the pending change")
    assert_equal(
        result["cmd"],
        [UV_BIN, "tool", "install", "--force", "--reinstall", SPEC],
        "check mode must report the exact reinstall command",
    )
    assert_equal(commands, [], "check mode must not invoke uv")


def test_reinstall_does_not_duplicate_force(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pass --force once when both force and reinstall are requested."""
    commands = _stub_uv(monkeypatch, {})

    run_module(
        uv_tool, {"name": "demo", "spec": SPEC, "reinstall": True, "force": True}
    )

    assert_equal(commands[0].count("--force"), 1, "--force must appear exactly once")


def test_version_mismatch_installs_the_requested_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install when the installed version differs, with no reinstall flags."""
    commands = _stub_uv(monkeypatch, {"demo": "1.0.0"})

    result = run_module(uv_tool, {"name": "demo", "version": "2.0.0"})

    assert_is(result["changed"], True, "a different version must be installed")
    assert_equal(
        commands,
        [[UV_BIN, "tool", "install", "demo==2.0.0"]],
        "a version mismatch needs a plain install of the requested version",
    )


def test_matching_version_is_current_whatever_the_recorded_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Compare versions only: a matching version never inspects the receipt."""
    commands = _stub_uv(monkeypatch, {"demo": "2.0.0"})

    result = run_module(uv_tool, {"name": "demo", "spec": SPEC, "version": "2.0.0"})

    assert_is(result["changed"], False, "an equal version is current")
    assert_equal(commands, [], "a current tool must not invoke uv")
