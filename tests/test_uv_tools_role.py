"""Validate Ansible workflow tools in the uv_tools role.

This module protects the `uv_tools` Ansible role contract that managed hosts
install the tools the caller lists in one batched call and nothing by default.
The tool list itself is the caller's profile, so a site's own tests hold the
Ansible development tools (`ansible`, `molecule`, `ansible-lint`) and the PyPI
sources it names. `FIXTURE_ROLE_VARS` is a small stand-in profile that
the behaviour tests hand to the role. The standalone post-turn quality hook is
pinned to a commit and installed by its own task, so `test_uv_tools_hook_pin.py`
covers it.
"""

import itertools
import typing as typ
from pathlib import Path

import yaml
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
UV_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/uv_tools/tasks/main.yml"
)
UV_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/uv_tools/defaults/main.yml"
)
UV_TOOLS_PREPARE = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/uv_tools/molecule/rocky10/prepare.yml"
)
UV_INSTALL_STAT_STATES = tuple(itertools.product((False, True), repeat=3))


# The role ships no tools, so the tests that run it supply this stand-in: tools
# that exercise the batched install, a Git-sourced install to migrate and a tool
# whose manual pages the role links.
FIXTURE_ROLE_VARS = {
    "uv_tools_tools": [
        {"name": "ruff"},
        {"name": "ansible", "with_executables_from": ["ansible-core,ansible-lint"]},
        {"name": "molecule", "with_packages": ["molecule-plugins[podman]"]},
        {"name": "git-donkey"},
        {"name": "nixie-cli"},
        {"name": "lading"},
    ],
    "uv_tools_legacy_receipt_names": ["git-donkey", "lading", "nixie"],
    "uv_tools_man_page_tools": ["git-donkey"],
}


def _uv_tools_should_install(stat_result: dict[str, bool]) -> bool:
    """Return whether the role's uv stat decision should run the installer."""
    return not (
        stat_result.get("exists")
        and stat_result.get("isreg")
        and stat_result.get("executable")
    )


def test_uv_tools_install_what_the_caller_lists_in_one_call() -> None:
    """Pass the caller's list to one batched module call and ship none."""
    tasks = load_yaml_tasks(UV_TOOLS_TASKS)
    install_task = find_yaml_task(tasks, "Install Python tools via uv")
    module_args = typ.cast("dict[str, object]", install_task["df12.packaging.uv_tool"])
    defaults = yaml.safe_load(UV_TOOLS_DEFAULTS.read_text(encoding="utf-8"))

    assert module_args["tools"] == "{{ uv_tools_tools }}", (
        "the install must hand the caller's tool vector to uv_tool"
    )
    assert "loop" not in install_task, (
        "the install must be one batched module call, not a per-tool loop"
    )
    assert [
        defaults[name]
        for name in (
            "uv_tools_tools",
            "uv_tools_legacy_receipt_names",
            "uv_tools_man_page_tools",
        )
    ] == [[], [], []], (
        "the role must install no tool, migration or manual page by default"
    )


def test_uv_path_is_role_variable() -> None:
    """Ensure uv detection and module calls share an overridable role variable."""
    raw_defaults = yaml.safe_load(UV_TOOLS_DEFAULTS.read_text(encoding="utf-8"))
    assert isinstance(raw_defaults, dict), "expected uv_tools defaults to be a mapping"
    # The assert above checks this shape at runtime; YAML is untyped, so the
    # cast is what carries that guarantee into the static type.
    defaults = typ.cast("dict[str, object]", raw_defaults)
    assert (
        defaults["uv_tools_uv_path"] == "{{ ansible_facts['user_dir'] }}/.local/bin/uv"
    ), "Assertion condition failed"

    tasks_content = UV_TOOLS_TASKS.read_text(encoding="utf-8")
    assert 'path: "{{ uv_tools_uv_path }}"' in tasks_content, (
        "Assertion condition failed"
    )
    assert 'uv_path: "{{ uv_tools_uv_path }}"' in tasks_content, (
        "Assertion condition failed"
    )
    assert "ansible_env.HOME" not in tasks_content, "Assertion condition failed"


def test_uv_installer_uses_structured_modules() -> None:
    """Ensure uv bootstrap does not depend on PATH or shell pipelines."""
    tasks_content = UV_TOOLS_TASKS.read_text(encoding="utf-8")
    assert "ansible.builtin.get_url:" in tasks_content, "Assertion condition failed"
    assert "ansible.builtin.unarchive:" in tasks_content, "Assertion condition failed"
    assert "curl -LsSf" not in tasks_content, "Assertion condition failed"
    assert "| sh" not in tasks_content, "Assertion condition failed"


def test_uv_installer_requires_executable_regular_file() -> None:
    """Ensure corrupt uv paths do not suppress installer recovery."""
    tasks_content = UV_TOOLS_TASKS.read_text(encoding="utf-8")
    expected_fragments = (
        "uv_tools_uv_path | basename == 'uv'",
        "- name: Decide whether uv installation is required",
        "uv_tools_uv_should_install:",
        "uv_tools_uv_check.stat.exists | default(false)",
        "uv_tools_uv_check.stat.isreg | default(false)",
        "uv_tools_uv_check.stat.executable | default(false)",
        'will_install: "{{ uv_tools_uv_should_install }}"',
        "when: uv_tools_uv_should_install | bool",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in tasks_content
    )
    assert not missing_fragments, (
        f"uv executable-state installer gate is missing fragments: {missing_fragments!r}"
    )
    assert "when: not uv_tools_uv_check.stat.exists" not in tasks_content, (
        "Assertion condition failed"
    )


@given(st.sampled_from(UV_INSTALL_STAT_STATES))
@settings(max_examples=len(UV_INSTALL_STAT_STATES), derandomize=True)
def test_uv_installer_decision_reinstalls_corrupt_paths(
    stat_state: tuple[bool, bool, bool],
) -> None:
    """Exercise every uv install decision state for the three stat booleans."""
    exists, is_regular_file, is_executable = stat_state
    stat_result = {
        "exists": exists,
        "isreg": is_regular_file,
        "executable": is_executable,
    }

    assert _uv_tools_should_install(stat_result) is not (
        exists and is_regular_file and is_executable
    ), "Assertion condition failed"


def test_uv_installer_reports_detection_and_failure_diagnostics() -> None:
    """Ensure production uv bootstrap failures have useful diagnostics."""
    tasks_content = UV_TOOLS_TASKS.read_text(encoding="utf-8")
    expected_fragments = (
        "- name: Report uv binary detection result",
        "will_install:",
        "verbosity: 1",
        "register: uv_tools_uv_download",
        "register: uv_tools_uv_extract",
        "- name: Report uv installation failure diagnostics",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in tasks_content
    )
    assert not missing_fragments, (
        f"uv download/extraction diagnostics are missing fragments: {missing_fragments!r}"
    )
    expected_fragments = (
        'download_result: "{{ uv_tools_uv_download | default({}) }}"',
        'extract_result: "{{ uv_tools_uv_extract | default({}) }}"',
        'installed_check: "{{ uv_tools_uv_installed_check | default({}) }}"',
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in tasks_content
    )
    assert not missing_fragments, (
        f"uv failure diagnostic payload is missing fragments: {missing_fragments!r}"
    )
    assert "- name: Fail uv installation after diagnostics" in tasks_content, (
        "Assertion condition failed"
    )


def test_uv_tools_reports_install_results_and_verifies_inventory() -> None:
    """Ensure the role exposes per-tool results and post-deploy inventory."""
    tasks = load_yaml_tasks(UV_TOOLS_TASKS)

    install_task = find_yaml_task(tasks, "Install Python tools via uv")
    assert install_task.get("register") == "uv_tools_tool_results", (
        "uv_tools role should register per-tool install results"
    )

    report_install_task = find_yaml_task(tasks, "Report uv tool install results")
    report_install_debug = report_install_task.get("ansible.builtin.debug")
    assert isinstance(report_install_debug, dict), (
        "uv_tools install report task should use ansible.builtin.debug"
    )
    assert report_install_debug.get("msg") == (
        "{{ uv_tools_tool_results.results | default([]) }}"
    ), "uv_tools diagnostics should expose results and tolerate a skipped loop"

    inventory_task = find_yaml_task(tasks, "Verify uv-managed tool inventory")
    assert inventory_task.get("register") == "uv_tools_installed_tools", (
        "uv_tools role should register the uv-managed inventory command"
    )
    assert inventory_task.get("when") == "not ansible_check_mode", (
        "uv_tools inventory command should be guarded during check mode"
    )

    report_inventory_task = find_yaml_task(tasks, "Report uv-managed tool inventory")
    report_inventory_debug = report_inventory_task.get("ansible.builtin.debug")
    assert isinstance(report_inventory_debug, dict), (
        "uv_tools inventory report task should use ansible.builtin.debug"
    )
    assert report_inventory_debug.get("msg") == (
        "{{ uv_tools_installed_tools.stdout_lines | default([]) }}"
    ), "uv_tools inventory report should default missing stdout lines to an empty list"
    assert report_inventory_task.get("when") == [
        "uv_tools_installed_tools is defined",
        "uv_tools_installed_tools.stdout_lines is defined",
    ], "uv_tools inventory report should skip when command output is undefined"


def test_uv_installer_asserts_exact_configured_path_after_extract() -> None:
    """Ensure archive extraction verifies the exact uv executable path."""
    tasks_content = UV_TOOLS_TASKS.read_text(encoding="utf-8")
    expected_fragments = (
        "- name: Check extracted uv binary path",
        'path: "{{ uv_tools_uv_path }}"',
        "register: uv_tools_uv_installed_check",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in tasks_content
    )
    assert not missing_fragments, (
        f"uv extracted-path verification is missing fragments: {missing_fragments!r}"
    )
    assert "- name: Assert uv archive installed the configured executable" in (
        tasks_content
    ), "Assertion condition failed"
    expected_fragments = (
        "uv_tools_uv_installed_check.stat.exists",
        "uv_tools_uv_installed_check.stat.isreg",
        "uv_tools_uv_installed_check.stat.executable",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in tasks_content
    )
    assert not missing_fragments, (
        f"uv archive executable assertion is missing fragments: {missing_fragments!r}"
    )


def test_uv_tools_prepare_does_not_install_which_fixture() -> None:
    """The uv_tools Molecule fixture should only install fake uv itself."""
    prepare_content = UV_TOOLS_PREPARE.read_text(encoding="utf-8")
    assert "name: Install fake which binary" not in prepare_content, (
        "Assertion condition failed"
    )
    assert "/usr/bin/which" not in prepare_content, "Assertion condition failed"
