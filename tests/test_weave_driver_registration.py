"""Contracts for the Weave role's global driver registration.

The role registers the merge driver in global Git configuration, asserts that
the canonical executable is installed, and only then imports the user-wide
enrolment tasks covered by ``test_weave_activation``. These tests inspect
``tasks/main.yml`` and render its recorded driver command; they do not execute
Ansible or the driver.
"""

import shlex
import typing as typ
from pathlib import Path

from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module
from weave_driver_command import render_weave_driver_command

ROOT = Path(__file__).resolve().parents[1]
MAIN_TASKS = (
    ROOT / "ansible/ansible_collections/df12/workstation/roles/weave/tasks/main.yml"
)
DRIVER_NAME = "Configure weave merge driver command"
DRIVER_ASSERT_NAME = "Assert the Weave driver is installed before enrolment"
IMPORT_NAME = "Enrol reviewed file types in Weave through global attributes"
LEGACY_IMPORT_NAME = "Remove legacy global Weave activation"


def test_driver_is_registered_and_installed_before_enrolment() -> None:
    """No enrolled merge may select a driver Git cannot run."""
    tasks = load_yaml_tasks(MAIN_TASKS)
    names = [typ.cast("str", task["name"]) for task in tasks]
    assert names.index(DRIVER_NAME) < names.index(DRIVER_ASSERT_NAME), (
        "the driver must be registered before its installation is asserted"
    )
    assert names.index(DRIVER_ASSERT_NAME) < names.index(IMPORT_NAME), (
        "enrolment must follow the installed-driver assertion"
    )
    assert names[-1] == IMPORT_NAME, "enrolment must be the role's final step"
    imported = find_yaml_task(tasks, IMPORT_NAME)["ansible.builtin.import_tasks"]
    assert imported == "attributes.yml", "enrolment must import attributes.yml"
    assert names[0] == LEGACY_IMPORT_NAME, (
        "legacy removal only narrows enrolment, so it must run first"
    )
    legacy = find_yaml_task(tasks, LEGACY_IMPORT_NAME)["ansible.builtin.import_tasks"]
    assert legacy == "legacy.yml", "legacy removal must import legacy.yml"
    assertion = find_yaml_task(tasks, DRIVER_ASSERT_NAME)
    assert assertion["when"] == "not ansible_check_mode", (
        "check mode on a fresh host must not require an installed driver"
    )


def test_registered_driver_name_describes_user_wide_enrolment() -> None:
    """The recorded driver name must match the enrolment policy."""
    task = find_yaml_task(
        load_yaml_tasks(MAIN_TASKS), "Configure weave merge driver name"
    )
    config = task_module(task, "community.general.git_config")
    message = "the global driver name must describe user-wide enrolment"
    assert config["name"] == "merge.weave.name", message
    assert config["value"] == "Entity-level semantic merge (user-wide enrolment)", (
        message
    )
    assert config["scope"] == "global", message


def test_registered_driver_uses_canonical_binary_and_stderr_events(
    tmp_path: Path,
) -> None:
    """A PATH-shadowing binary must not intercept enrolled Git merges."""
    task = find_yaml_task(load_yaml_tasks(MAIN_TASKS), DRIVER_NAME)
    home = tmp_path / "owner with spaces"
    rendered = render_weave_driver_command(task, home=str(home))
    expected_argv = [
        "WEAVE_EVENT=1",
        str(home / ".cargo/bin/weave-driver"),
        *("%O", "%A", "%B", "%L", "%P"),
    ]
    assert shlex.split(rendered) == expected_argv, (
        "A PATH-shadowing binary must not intercept enrolled Git merges."
    )
    assert task_module(task, "community.general.git_config")["scope"] == "global", (
        "the driver must be registered in global Git configuration"
    )


def test_standard_conflicts_use_zdiff3() -> None:
    """Bypassed merges must use Git's base-aware conflict presentation."""
    task = find_yaml_task(
        load_yaml_tasks(MAIN_TASKS), "Configure base-aware Git conflict style"
    )
    assert task_module(task, "community.general.git_config") == {
        "name": "merge.conflictStyle",
        "value": "zdiff3",
        "scope": "global",
    }, "Bypassed merges must use Git's base-aware conflict presentation."
