"""Regression tests for DeepSeek-TUI owner-user deployment wiring.

These tests connect the top-level site playbook to the reusable
`df12.agent_configs.deepseek_tui` collection role. They verify that
`ansible/site.yml` runs the role after Bun is available and before the broader
agent-tools policy, and that the role's Python dependency tasks only escalate
when root privileges are actually required.
"""

import collections.abc as cabc
import pathlib
import subprocess
from pathlib import Path

import pytest
import yaml
from syrupy.assertion import SnapshotAssertion
from test_fake_bun_utils import run_fake_bun_and_get_jsonl_entry

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_MOLECULE_CONVERGE = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10/converge.yml"
)
ROLE_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui/tasks/main.yml"
)
ROLE_DEFAULTS = ROLE_TASKS.parent.parent / "defaults" / "main.yml"


def test_deepseek_tui_system_packages_install_as_root() -> None:
    """Verify that deepseek tui system packages install as root."""
    tasks = yaml.safe_load(ROLE_TASKS.read_text())
    package_task = next(
        task
        for task in tasks
        if task["name"]
        == "Ensure DeepSeek-TUI module Python package installer is available"
    )

    assert package_task["when"] == "deepseek_tui_manage_python_dependencies | bool", (
        "the system package task's when condition must equal "
        "'deepseek_tui_manage_python_dependencies | bool'"
    )
    assert package_task["become"] == (
        "{{ ansible_user_id is not defined or ansible_user_id != 'root' }}"
    ), "the system package task must only escalate from non-root contexts"
    assert package_task.get("become_user") == "root", (
        "RPM installation must run as root when reached from ansible/site.yml"
    )

    pip_task = next(
        task
        for task in tasks
        if task["name"]
        == "Ensure DeepSeek-TUI module Python dependencies are installed"
    )
    assert pip_task["when"] == "deepseek_tui_manage_python_dependencies | bool", (
        "the Python dependency task's when condition must equal "
        "'deepseek_tui_manage_python_dependencies | bool'"
    )
    assert pip_task["become"] == (
        "{{ ansible_user_id is not defined or ansible_user_id != 'root' }}"
    ), "the Python dependency task must only escalate from non-root contexts"
    assert pip_task.get("become_user") == "root", (
        "Python dependency installation must run as root when escalation is needed"
    )


def test_deepseek_tui_package_version_floats() -> None:
    """Verify that playbook refreshes preserve user-updated DeepSeek-TUI versions."""
    tasks = yaml.safe_load(ROLE_TASKS.read_text())
    defaults = yaml.safe_load(ROLE_DEFAULTS.read_text())
    install_task = next(
        task
        for task in tasks
        if task["name"] == "Install DeepSeek-TUI package globally via Bun"
    )

    assert "version" not in install_task["df12.agent_configs.bun_global"], (
        "DeepSeek-TUI must be installed without an exact package version"
    )
    assert "deepseek_tui_version" not in defaults, (
        "the role must not expose a default that restores a removed package pin"
    )


def test_agent_tools_molecule_keeps_deepseek_tui_dependency_management() -> None:
    """Ensure the agent_tools scenario enables isolated runtime configuration."""
    plays = yaml.safe_load(AGENT_TOOLS_MOLECULE_CONVERGE.read_text())
    converge_play = plays[0]
    fake_bun_log_cleanup = next(
        task
        for task in converge_play["pre_tasks"]
        if task["name"] == "Remove previous fake Bun command log"
    )

    assert converge_play["vars"]["deepseek_tui_manage_python_dependencies"] is True, (
        "agent-tools Molecule fixture must install DeepSeek-TUI dependencies"
    )
    assert converge_play["vars"]["agent_tools_run_runtime_config"] is True, (
        "agent-tools Molecule fixture must exercise runtime configuration"
    )
    assert converge_play["vars"]["agent_tools_install_context_pack"] is False, (
        "agent-tools Molecule fixture must avoid the networked context_pack installer"
    )
    assert converge_play["vars"]["agent_tools_configure_codex_features"] is False, (
        "agent-tools Molecule fixture must avoid unrelated Codex feature writes"
    )
    assert converge_play["vars"]["agent_tools_goose_models_enabled"] is False, (
        "agent-tools Molecule fixture must avoid model-provider credentials"
    )
    assert (
        converge_play["vars"]["agent_tools_configure_factory_droid_runtime"] is True
    ), "agent-tools Molecule fixture must render Factory Droid runtime configuration"
    assert (
        converge_play["vars"]["agent_tools_firecrawl_api_key"] == "test-firecrawl-token"
    ), "agent-tools Molecule fixture must use the deterministic Firecrawl token"
    assert fake_bun_log_cleanup["changed_when"] is False, "Assertion condition failed"


@pytest.mark.parametrize(
    ("cmd_args", "argv_predicate"),
    [
        pytest.param(
            ("install", "-g", "deepseek-tui"),
            lambda argv: argv[:2] == ["install", "-g"],
            id="install",
        ),
        pytest.param(
            ("pm", "trust", "deepseek-tui"),
            lambda argv: argv == ["pm", "trust", "deepseek-tui"],
            id="trust",
        ),
    ],
)
def test_fake_bun_jsonl_snapshot(
    fake_bun: tuple[cabc.Callable[..., subprocess.CompletedProcess[str]], pathlib.Path],
    snapshot: SnapshotAssertion,
    cmd_args: tuple[str, ...],
    argv_predicate: cabc.Callable[[list[str]], bool],
) -> None:
    """Verify fake Bun JSONL entries for deepseek-tui operations match snapshots."""
    invoke, log_path = fake_bun
    assert (
        run_fake_bun_and_get_jsonl_entry(invoke, log_path, cmd_args, argv_predicate)
        == snapshot
    ), "Assertion condition failed"
