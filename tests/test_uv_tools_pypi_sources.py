"""Validate legacy-receipt migration and manual-page publication in uv_tools.

Which tools migrate, install from PyPI and publish pages is the caller's choice,
so a site's own tests hold those values.
"""

from test_uv_tools_role import UV_TOOLS_TASKS
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks


def test_uv_tools_migrates_legacy_git_install_receipts() -> None:
    """Remove legacy Git environments before installing PyPI replacements."""
    tasks = load_yaml_tasks(UV_TOOLS_TASKS)

    directory_task = find_yaml_task(tasks, "Discover the uv tool directory")
    assert directory_task.get("ansible.builtin.command") == {
        "argv": ["{{ uv_tools_uv_path }}", "tool", "dir"]
    }, "uv tool directory discovery must use the configured executable"
    assert directory_task.get("changed_when") is False, (
        "uv tool directory discovery must be read-only"
    )
    assert directory_task.get("check_mode") == (
        "{{ ansible_check_mode and uv_tools_uv_should_install }}"
    ), "directory discovery must run in check mode only when uv already exists"
    assert directory_task.get("when") == (
        "not (ansible_check_mode and uv_tools_uv_should_install)"
    ), "directory discovery must skip a first-run check where uv is only predictive"
    assert directory_task.get("register") == "uv_tools_directory", (
        "uv tool directory discovery must register its output"
    )

    receipt_task = find_yaml_task(tasks, "Read legacy uv tool receipts")
    assert receipt_task.get("df12.packaging.uv_tool_receipt_info") == {
        "tool_dir": "{{ uv_tools_directory.stdout }}",
        "tools": "{{ uv_tools_legacy_receipt_names }}",
    }, "one receipt read must cover every migrated tool in uv's tool directory"
    assert "loop" not in receipt_task, "receipts are read in one call, not per tool"
    assert receipt_task.get("register") == "uv_tools_legacy_receipts", (
        "receipt reads must register their content"
    )

    removal_task = find_yaml_task(tasks, "Remove legacy Git-sourced uv tools")
    removal_module = removal_task.get("df12.packaging.uv_tool")
    assert isinstance(removal_module, dict), "removal must call the uv_tool module"
    assert removal_module.get("state") == "absent", "legacy tools are removed"
    assert removal_module.get("uv_path") == "{{ uv_tools_uv_path }}", (
        "removal must use the configured uv executable"
    )
    assert "names" in removal_module, "removal must pass one vector of tool names"
    assert "loop" not in removal_task, "removal is one batched call"


def test_first_run_check_skips_tasks_that_need_the_predictive_uv_binary() -> None:
    """Avoid invoking uv when check mode has not installed it physically."""
    tasks = load_yaml_tasks(UV_TOOLS_TASKS)
    guard = "not (ansible_check_mode and uv_tools_uv_should_install)"
    guarded_tasks = (
        "Discover the uv tool directory",
        "Read legacy uv tool receipts",
        "Remove legacy Git-sourced uv tools",
        "Install Python tools via uv",
        "Publish managed tool manual pages",
    )

    for task_name in guarded_tasks:
        task = find_yaml_task(tasks, task_name)
        configured_conditions = task.get("when", [])
        if isinstance(configured_conditions, str):
            conditions = (configured_conditions,)
        else:
            assert isinstance(configured_conditions, list), (
                f"{task_name} must declare its conditions as a string or list"
            )
            assert all(
                isinstance(condition, str) for condition in configured_conditions
            ), f"{task_name} must declare only string conditions"
            conditions = tuple(str(condition) for condition in configured_conditions)
        assert guard in conditions, (
            f"{task_name} must skip when uv is unavailable during a first-run check"
        )


def test_install_report_handles_missing_check_mode_results() -> None:
    """Report no installs when a first-run check skips the installation loop."""
    tasks = load_yaml_tasks(UV_TOOLS_TASKS)
    report_task = find_yaml_task(tasks, "Report uv tool install results")

    assert report_task.get("ansible.builtin.debug") == {
        "msg": "{{ uv_tools_tool_results.results | default([]) }}",
        "verbosity": 1,
    }, "the install report must tolerate a skipped loop without results"


def test_uv_tools_publishes_the_listed_tools_manual_pages() -> None:
    """Link each listed tool's installed pages into the managed user manpath."""
    tasks = load_yaml_tasks(UV_TOOLS_TASKS)

    link_task = find_yaml_task(tasks, "Publish managed tool manual pages")
    assert link_task.get("df12.packaging.uv_tool_links") == {
        "source_dir": "{{ uv_tools_directory.stdout }}/{{ item }}/share/man/man1",
        "pattern": "*.1",
        "dest_dir": "{{ uv_tools_man1_dir }}",
    }, "each listed tool's wheel pages must be linked into the user manpath"
    assert link_task.get("loop") == "{{ uv_tools_man_page_tools }}", (
        "publication must follow the caller's list of tools"
    )
