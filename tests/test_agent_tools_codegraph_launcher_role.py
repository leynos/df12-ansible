"""Role convergence tests for the shared CodeGraph launcher.

Run with::

    uv run pytest tests/test_agent_tools_codegraph_launcher_role.py
"""

import stat
from pathlib import Path

from agent_tools_fake_systemctl import CODEGRAPH_UNIT
from agent_tools_fake_systemctl_factory import read_systemctl_calls
from test_agent_tools_service_utils import (
    AgentToolsRoleRunConfig,
    run_agent_tools_role,
)

LAUNCHER_RELATIVE_PATH = Path(".local/bin/codegraph-mcp")
LAUNCHER_SOURCE = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph-mcp"
)
MODULE_DIRECTORY_RELATIVE_PATH = Path(".local/bin/codegraph_mcp")
MODULE_SOURCE_DIRECTORY = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph_mcp"
)
MODULE_NAMES = (
    "__init__.py",
    "common.py",
    "lody_tree.py",
    "managed_engine.py",
    "relay.py",
    "socket_identity.py",
    "socket_peer.py",
    "workspace.py",
)


def _assert_support_modules_installed(home_dir: Path) -> None:
    """Require every private launcher module to match its managed source."""
    installed_directory = home_dir / MODULE_DIRECTORY_RELATIVE_PATH
    assert installed_directory.is_dir(), (
        "the role must install the private module package beside the guard"
    )
    for module_name in MODULE_NAMES:
        installed = installed_directory / module_name
        source = MODULE_SOURCE_DIRECTORY / module_name
        assert installed.read_bytes() == source.read_bytes(), (
            f"the role must install the checked-in launcher module {module_name}"
        )
        assert stat.S_IMODE(installed.stat().st_mode) == 0o644, (
            f"private launcher module {module_name} must not be executable"
        )


def _converge(config: AgentToolsRoleRunConfig) -> list[list[str]]:
    """Apply the role successfully and return recorded systemctl calls."""
    result = run_agent_tools_role(config)
    assert result.returncode == 0, result.stderr + result.stdout
    return read_systemctl_calls(config.tmp_path / "systemctl.jsonl")


def test_fresh_launcher_directories_are_safe_in_check_mode(tmp_path: Path) -> None:
    """Skip file copies when check mode only predicts new parent directories."""
    result = run_agent_tools_role(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path / "check-mode",
            home_dir=tmp_path / "fresh-home",
            role_tasks_from="codegraph_launcher.yml",
            check_mode=True,
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout
    assert "Install managed CodeGraph MCP launcher" in result.stdout, (
        "check mode must report the main launcher copy as skipped"
    )
    assert "Install managed CodeGraph launcher support modules" in result.stdout, (
        "check mode must report the support module copies as skipped"
    )
    assert not (tmp_path / "fresh-home/.local/bin/codegraph-mcp").exists(), (
        "check mode must not create managed files beneath directories it only predicts"
    )


def test_launcher_changes_and_idempotence_do_not_restart_daemon(
    tmp_path: Path,
) -> None:
    """Install the launcher executable and leave it untouched on re-converge."""
    home_dir = tmp_path / "home"
    first_config = AgentToolsRoleRunConfig(
        tmp_path=tmp_path / "first",
        home_dir=home_dir,
        manage_codegraph_daemon=True,
    )
    _converge(first_config)
    launcher = home_dir / LAUNCHER_RELATIVE_PATH

    assert launcher.read_bytes() == LAUNCHER_SOURCE.read_bytes(), (
        "the role must install the checked-in managed launcher"
    )
    assert stat.S_IMODE(launcher.stat().st_mode) == 0o755, (
        "the managed launcher must be executable by configured clients"
    )
    _assert_support_modules_installed(home_dir)
    launcher.write_text("package update overwrote the guard\n", encoding="utf-8")
    support_module = home_dir / MODULE_DIRECTORY_RELATIVE_PATH / "common.py"
    support_module.write_text(
        "package update overwrote the guard module\n", encoding="utf-8"
    )
    second_config = AgentToolsRoleRunConfig(
        tmp_path=tmp_path / "second",
        home_dir=home_dir,
        manage_codegraph_daemon=True,
    )
    calls = _converge(second_config)

    assert launcher.read_bytes() == LAUNCHER_SOURCE.read_bytes(), (
        "the role must restore its policy guard after its file is overwritten"
    )
    managed_mtime = launcher.stat().st_mtime_ns
    module_mtime = support_module.stat().st_mtime_ns
    assert stat.S_IMODE(launcher.stat().st_mode) == 0o755, (
        "the second converge must preserve executable permissions"
    )
    _assert_support_modules_installed(home_dir)
    service_actions = {
        ("--user", "daemon-reload"),
        ("--user", "start", CODEGRAPH_UNIT),
        ("--user", "restart", CODEGRAPH_UNIT),
    }
    assert not any(tuple(call) in service_actions for call in calls), (
        f"a launcher-only repair must not reload or restart the daemon; saw {calls!r}"
    )

    third_config = AgentToolsRoleRunConfig(
        tmp_path=tmp_path / "third",
        home_dir=home_dir,
        manage_codegraph_daemon=True,
    )
    third_calls = _converge(third_config)
    assert launcher.stat().st_mtime_ns == managed_mtime, (
        "an unchanged converge must not replace the managed launcher"
    )
    assert module_mtime == support_module.stat().st_mtime_ns, (
        "an unchanged converge must not replace managed support modules"
    )
    assert not any(tuple(call) in service_actions for call in third_calls), (
        f"an unchanged second convergence must not restart the daemon; saw {third_calls!r}"
    )


def test_package_update_restarts_engine_and_preserves_managed_launcher(
    tmp_path: Path,
) -> None:
    """Keep the guard separate from the upstream package install path."""
    home_dir = tmp_path / "home"
    _converge(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path / "first",
            home_dir=home_dir,
            manage_codegraph_daemon=True,
            codegraph_runtime_state="active",
        )
    )
    _converge(
        AgentToolsRoleRunConfig(
            tmp_path=tmp_path / "second",
            home_dir=home_dir,
            manage_codegraph_daemon=True,
            codegraph_runtime_state="active",
            bun_package_changed=True,
        )
    )

    assert (home_dir / LAUNCHER_RELATIVE_PATH).read_bytes() == (
        LAUNCHER_SOURCE.read_bytes()
    ), "an upstream package update must preserve the separately managed launcher"
    _assert_support_modules_installed(home_dir)
