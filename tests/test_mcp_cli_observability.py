"""Regression tests for mcp_cli registry diagnostics.

The mcp_cli role reports only bounded registry outcomes at Ansible verbosity
level one. These tests keep that observability opt-in and prevent preserved
operator configuration, which may contain credentials, from reaching output.
"""

import re
from pathlib import Path
from types import ModuleType

import pytest
from conftest import update_mcp_cli_registry
from jinja2 import Environment
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_CLI_ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/mcp_cli"


@pytest.fixture(scope="module")
def defaults() -> dict[str, object]:
    """Load the MCP CLI role defaults once for observability contracts."""
    return load_yaml_mapping(MCP_CLI_ROLE / "defaults/main.yml")


@pytest.fixture(scope="module")
def tasks() -> list[YamlTask]:
    """Load the MCP CLI role tasks once for observability contracts."""
    return load_yaml_tasks(MCP_CLI_ROLE / "tasks/main.yml")


def test_mcp_cli_debug_defaults_are_opt_in(defaults: dict[str, object]) -> None:
    """Production defaults leave verbose MCP registry diagnostics disabled."""
    assert defaults.get("mcp_cli_debug") is False, (
        "mcp_cli diagnostics must remain opt-in on production hosts"
    )


def test_mcp_cli_debug_message_is_gated_and_bounded(tasks: list[YamlTask]) -> None:
    """Debug output requires explicit opt-in and uses only bounded identifiers."""
    report = find_yaml_task(tasks, "Report mcp CLI registry merge outcome")
    report_config = task_module(report, "ansible.builtin.debug")
    report_message = str(report_config.get("msg"))

    assert report_config.get("verbosity") == 1, (
        "mcp_cli diagnostics must require Ansible verbose output"
    )
    assert report.get("when") == ["mcp_cli_debug | bool"], (
        "mcp_cli diagnostics must require an explicit opt-in transaction"
    )
    assert "mcp_cli_registry_transaction.changed" in report_message, (
        "mcp_cli diagnostics must report whether the registry merge changed state"
    )
    assert "mcp_cli_registry_transaction.metrics" in report_message, (
        "mcp_cli diagnostics must report bounded transaction telemetry"
    )


def test_mcp_cli_rendered_debug_diagnostics_are_secret_safe(
    tasks: list[YamlTask],
) -> None:
    """Rendered success diagnostics omit managed server values and credentials."""
    report = find_yaml_task(tasks, "Report mcp CLI registry merge outcome")
    report_config = task_module(report, "ansible.builtin.debug")
    report_message = str(report_config.get("msg"))
    rendered_message = (
        Environment(autoescape=True)
        .from_string(report_message)
        .render(
            mcp_cli_registry_transaction={
                "changed": True,
                "registry_state": "existing",
                "metrics": {
                    "lock": {"outcome": "contended", "retries": 1, "duration_ms": 100},
                    "read_merge_write": {"duration_ms": 2},
                    "transaction": {"duration_ms": 102},
                },
            },
            mcp_cli_servers={"managed": {"credential": "managed-secret"}},
        )
    )
    assert (
        "lock=contended" in rendered_message and "lock_retries=1" in rendered_message
    ), "the diagnostic must report successful lock contention"
    assert "managed-secret" not in rendered_message, (
        "timing diagnostics must not disclose managed server values"
    )


def test_mcp_cli_transaction_task_safeguards(tasks: list[YamlTask]) -> None:
    """The registry module protects inputs without censoring safe categories."""
    transaction = find_yaml_task(
        tasks, "Transactionally merge the mcp CLI server registry"
    )
    assert "no_log" not in transaction, (
        "the transaction must retain its bounded failure categories"
    )
    assert transaction.get("diff") is False, (
        "the transaction must suppress registry content from diffs"
    )
    assert (
        task_module(transaction, "df12.agent_configs.mcp_cli_registry").get(
            "managed_servers"
        )
        == "{{ mcp_cli_servers }}"
    ), "the role must pass its declared servers to the registry module"


def test_mcp_cli_transaction_trace_is_bounded_and_secret_safe(
    capsys: pytest.CaptureFixture[str],
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """Registry traces expose fixed operation metrics without registry content."""
    registry_path = tmp_path / "servers.json"
    redaction_marker = "operator-private-value"

    update_mcp_cli_registry(
        registry_helper,
        registry_path,
        {"managed": {"credential": redaction_marker}},
    )

    trace_lines = capsys.readouterr().err.splitlines()
    assert trace_lines[0] == (
        "trace=mcp-cli span=registry-transaction operation=registry-update "
        "lifecycle=start outcome=start lock=not-attempted retry_count=0 duration_ms=0"
    ), "a transaction trace must begin with fixed, path-free labels"
    assert re.fullmatch(
        r"trace=mcp-cli span=registry-transaction operation=registry-update "
        r"lifecycle=finish outcome=updated lock=acquired retry_count=0 "
        r"duration_ms=\d+",
        trace_lines[1],
    ), "a successful transaction trace must report its fixed bounded metrics"
    assert redaction_marker not in "\n".join(trace_lines), (
        "transaction traces must not disclose managed server values"
    )
    assert str(registry_path) not in "\n".join(trace_lines), (
        "transaction traces must not disclose registry paths"
    )
