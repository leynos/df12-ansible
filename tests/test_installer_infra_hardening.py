"""Hardening contracts for TFLint and Conftest installation."""

from pathlib import Path

import pytest
from test_installer_hardening import (
    _always_task,
    _assert_arch_guard,
    _assert_committed_checksums,
    _assert_pinned_version,
    _assert_version_reinstall_gate,
    _defaults,
    _task,
)
from test_yaml_task_utils import load_yaml_tasks, task_module

ROLE_TASKS = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/infra_tools/tasks/main.yml"
)


def _assert_top_level_arch_guard(name: str, checksum_var: str) -> None:
    """Assert a pin guard runs before the plan, not only inside the installer."""
    assert name in [task.get("name") for task in load_yaml_tasks(ROLE_TASKS)], (
        "pin validation must gate the dry-run plan as well as the installer"
    )
    _assert_arch_guard("infra_tools", name, checksum_var)


@pytest.mark.parametrize(
    (
        "check_task_name",
        "expected_command",
        "install_contract",
    ),
    [
        pytest.param(
            "Check the installed TFLint version",
            "/usr/local/bin/tflint --version",
            (
                "Install TFLint from a pinned, checksummed release",
                "infra_tools_tflint_check",
                "infra_tools_tflint_version",
            ),
            id="tflint",
        ),
        pytest.param(
            "Check the installed Conftest version",
            "/usr/local/bin/conftest --version",
            (
                "Install Conftest from a pinned, checksummed release",
                "infra_tools_conftest_check",
                "infra_tools_conftest_version",
            ),
            id="conftest",
        ),
    ],
)
def test_version_gates_reinstall_on_version_change(
    check_task_name: str,
    expected_command: str,
    install_contract: tuple[str, str, str],
) -> None:
    """Version pin changes must re-run the matching tool installation."""
    _assert_version_reinstall_gate(
        check_task_name,
        expected_command,
        install_contract,
    )


def test_conftest_install_uses_committed_checksum_and_cleans_up() -> None:
    """Conftest installs a pinned archive verified by a committed checksum."""
    block = _task("infra_tools", "Install Conftest from a pinned, checksummed release")
    assert block.get("when") == [
        "not ansible_check_mode",
        (
            "infra_tools_conftest_version not in "
            "(infra_tools_conftest_check.stdout | default(''))"
        ),
    ], "Assertion condition failed"
    _assert_top_level_arch_guard(
        "Assert a pinned Conftest build exists for this architecture",
        "infra_tools_conftest_checksum",
    )
    download = _task("infra_tools", "Download and verify the pinned Conftest archive")
    get_url = task_module(download, "ansible.builtin.get_url")
    assert get_url.get("url") == "{{ infra_tools_conftest_download_url }}", (
        "Assertion condition failed"
    )
    assert get_url.get("checksum") == "{{ infra_tools_conftest_checksum }}", (
        "Assertion condition failed"
    )
    cleanup = _always_task(block, "Remove the Conftest download directory")
    assert task_module(cleanup, "ansible.builtin.file").get("state") == "absent", (
        "Assertion condition failed"
    )


def test_infra_tools_defaults_pin_versions_arches_and_checksums() -> None:
    """TFLint and Conftest versions, arch maps, and checksums are pinned."""
    _assert_pinned_version("infra_tools", "infra_tools_tflint_version")
    _assert_pinned_version("infra_tools", "infra_tools_conftest_version")
    defaults = _defaults("infra_tools")
    assert defaults["infra_tools_tflint_arch_map"] == {
        "x86_64": "amd64",
        "aarch64": "arm64",
    }, "Assertion condition failed"
    assert defaults["infra_tools_conftest_arch_map"] == {
        "x86_64": "x86_64",
        "aarch64": "arm64",
    }, "Assertion condition failed"
    _assert_committed_checksums("infra_tools", "infra_tools_tflint_checksums")
    _assert_committed_checksums("infra_tools", "infra_tools_conftest_checksums")
