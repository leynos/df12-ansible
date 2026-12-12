"""Regression tests for the floating Go package installation policy."""

import typing as typ
from pathlib import Path

import yaml
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
GO_PACKAGES_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/go_packages/tasks/main.yml"
)
GO_PACKAGES_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/go_packages/defaults/main.yml"
)


def _go_install_task() -> YamlTask:
    """Return the Go package installation task."""
    return find_yaml_task(load_yaml_tasks(GO_PACKAGES_TASKS), "Install Go packages")


def test_go_packages_use_floating_install_targets() -> None:
    """Resolve the current release only when a Go package is first installed."""
    task = _go_install_task()
    command = typ.cast("dict[str, object]", task.get("ansible.builtin.command"))

    assert command.get("cmd") == "go install {{ item.package }}@latest", (
        "Go install task must request the floating package target; "
        f"got {command.get('cmd')!r}"
    )


def test_go_packages_install_only_what_the_caller_lists() -> None:
    """Take the commands from the role argument and ship none of its own."""
    task = _go_install_task()
    defaults = yaml.safe_load(GO_PACKAGES_DEFAULTS.read_text(encoding="utf-8"))

    assert task.get("loop") == "{{ go_packages_commands }}", (
        f"Go install task must loop over go_packages_commands; got {task.get('loop')!r}"
    )
    assert defaults == {"go_packages_commands": []}, (
        f"the role must install nothing by default; got {defaults!r}"
    )


def test_go_package_installs_preserve_existing_binaries() -> None:
    """Skip Go installs when their expected binary is already present."""
    task = _go_install_task()
    args = typ.cast("dict[str, object]", task.get("args"))

    assert args.get("creates") == "{{ ansible_env.HOME }}/go/bin/{{ item.binary }}", (
        "Go install task must preserve an existing binary with its creates guard; "
        f"got {args.get('creates')!r}"
    )
    assert task.get("changed_when") is None, (
        "Go install task must use command changed-state semantics, "
        f"got changed_when={task.get('changed_when')!r}"
    )
