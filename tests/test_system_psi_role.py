"""Role-contract tests for the system role's PSI kernel argument handling.

The tests read the parsed YAML rather than running Ansible, so they pin the
guarantees that a behavioural run cannot observe: the role never reboots, the
reads that decide the change run in check mode, and the write tasks do not.
The behaviour itself is covered by ``test_system_psi_behaviour.py`` and by the
Rocky 10 Molecule scenario.
"""

from __future__ import annotations

import ast
import typing as typ
from pathlib import Path

import jinja2
import pytest
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
MAIN_TASKS = ROLE_DIR / "tasks/main.yml"
PSI_ENTRY_TASKS = ROLE_DIR / "tasks/psi.yml"
PSI_TASKS = ROLE_DIR / "tasks/psi_boot.yml"
PSI_FILE_TASKS = ROLE_DIR / "tasks/psi_token_file.yml"
PSI_TASK_FILES = (PSI_ENTRY_TASKS, PSI_TASKS, PSI_FILE_TASKS)
GRUBBY_ARGV_TASK = "Update every boot entry"
REBOOT_MODULES = ("ansible.builtin.reboot", "ansible.builtin.wait_for_connection")


@pytest.fixture(scope="module")
def psi_tasks() -> list[YamlTask]:
    """Return the parsed PSI entry task list."""
    return load_yaml_tasks(PSI_TASKS)


@pytest.fixture(scope="module")
def all_psi_tasks() -> list[YamlTask]:
    """Return every task of both PSI task files, nested tasks included."""
    return [
        task
        for path in PSI_TASK_FILES
        for task in iter_yaml_tasks(load_yaml_tasks(path))
    ]


def _argument_spec(option: str) -> dict[str, object]:
    """Return the argument-spec entry for one role option."""
    specs = load_yaml_mapping(ROLE_DIR / "meta/argument_specs.yml")
    options = typ.cast(
        "dict[str, dict[str, object]]",
        typ.cast("dict[str, dict[str, object]]", specs["argument_specs"])["main"][
            "options"
        ],
    )
    assert option in options, f"{option} must be documented in the argument spec"
    return options[option]


def test_psi_is_enabled_by_default() -> None:
    """The issue asks for PSI on by default; the spec and defaults must agree."""
    defaults = load_yaml_mapping(ROLE_DIR / "defaults/main.yml")
    spec = _argument_spec("system_psi_enabled")

    assert defaults["system_psi_enabled"] is True, "PSI must default to enabled"
    assert spec["type"] == "bool", "the switch must be a boolean option"
    assert spec["default"] is True, "the spec default must match the defaults file"


def test_main_includes_psi_tasks_after_the_repairs() -> None:
    """The kernel-argument work follows the repairs; only the timer comes later."""
    tasks = load_yaml_tasks(MAIN_TASKS)
    includes = [
        task["ansible.builtin.include_tasks"]
        for task in tasks
        if "ansible.builtin.include_tasks" in task
    ]

    assert includes[-2:] == ["psi.yml", "journald_flush_recovery.yml"], (
        "the PSI tasks must come after the repairs and just before the flush timer"
    )
    assert (
        tasks.index(
            next(
                t for t in tasks if t.get("ansible.builtin.include_tasks") == "psi.yml"
            )
        )
        == len(tasks) - 2
    ), "no repair may follow the PSI tasks"


def test_a_host_without_grubby_is_skipped_with_a_warning() -> None:
    """The step probes for grubby without a shell builtin and warns if absent."""
    entry = load_yaml_tasks(PSI_ENTRY_TASKS)
    lookup = find_yaml_task(entry, "Look for grubby")
    include = find_yaml_task(
        entry, "Manage the PSI kernel argument on a host that has grubby"
    )
    warning = find_yaml_task(entry, "Warn that the PSI kernel argument was skipped")
    command = task_module(lookup, "ansible.builtin.command")
    argv = [str(word) for word in typ.cast("list[object]", command["argv"])]

    assert argv[:2] == ["/bin/sh", "-c"], (
        "`command` is a shell builtin, so the lookup must run through a shell"
    )
    assert lookup.get("check_mode") is False, "the lookup only reads"
    assert include.get("ansible.builtin.include_tasks") == "psi_boot.yml", (
        "the body must run only through the guarded include"
    )
    assert "system_psi_grubby_lookup.rc == 0" in str(include["when"]), (
        "the body must be skipped when grubby is absent"
    )
    assert "system_psi_grubby_lookup.rc != 0" in str(warning["when"]), (
        "the skip must be reported"
    )


def test_role_never_reboots(all_psi_tasks: list[YamlTask]) -> None:
    """The operator picks the reboot window, so no task may reboot or shut down."""
    for task in all_psi_tasks:
        for module in REBOOT_MODULES:
            assert module not in task, f"{task.get('name')!r} must not use {module}"
        command = task.get("ansible.builtin.command")
        if isinstance(command, dict):
            argv = [str(word) for word in command.get("argv", [])]
            assert not {"reboot", "shutdown", "poweroff", "halt"} & set(argv), (
                f"{task.get('name')!r} must not reboot the host; got {argv}"
            )


def test_reads_run_in_check_mode_and_writes_do_not(psi_tasks: list[YamlTask]) -> None:
    """Check mode must read the real state but must never run the update."""
    read = find_yaml_task(psi_tasks, "Read the boot entries' kernel arguments")
    update = find_yaml_task(psi_tasks, GRUBBY_ARGV_TASK)

    assert read.get("check_mode") is False, (
        "grubby --info=ALL is read-only and must run in check mode so the "
        "change decision uses real state"
    )
    assert "check_mode" not in update, (
        "the grubby update must stay subject to check mode"
    )


def test_update_targets_every_entry_with_the_exact_argument(
    psi_tasks: list[YamlTask],
) -> None:
    """Both directions act on ALL entries and on the literal ``psi=1`` token."""
    update = find_yaml_task(psi_tasks, GRUBBY_ARGV_TASK)
    template = str(task_module(update, "ansible.builtin.command")["argv"])
    environment = jinja2.Environment(autoescape=False)
    environment.filters["bool"] = bool

    def render(*, is_wanted: bool) -> list[str]:
        """Render the argv template for one value of the switch."""
        rendered = environment.from_string(template).render(
            system_psi_grubby="grubby", system_psi_wanted=is_wanted
        )
        return typ.cast("list[str]", ast.literal_eval(rendered))

    assert render(is_wanted=True) == [
        "grubby",
        "--update-kernel=ALL",
        "--args=psi=1",
    ], "enabling must add psi=1 to every boot entry"
    assert render(is_wanted=False) == [
        "grubby",
        "--update-kernel=ALL",
        "--remove-args=psi=1",
    ], "disabling must remove psi=1 only"
    assert update.get("changed_when") is True, "an executed update is a change"


def test_check_mode_reports_the_pending_change(psi_tasks: list[YamlTask]) -> None:
    """Check mode skips the command, so a separate task must report the change."""
    report = find_yaml_task(
        psi_tasks, "Report the kernel-argument change in check mode"
    )

    assert report.get("changed_when") is True, "the report must count as a change"
    assert "ansible_check_mode" in str(report.get("when")), (
        "the report must only fire in check mode"
    )


def test_reboot_requirement_is_marked_and_cleared(psi_tasks: list[YamlTask]) -> None:
    """A marker is written when a reboot is pending and removed otherwise."""
    marker = find_yaml_task(psi_tasks, "Record that a reboot is pending")
    clear = find_yaml_task(psi_tasks, "Clear the pending reboot marker")

    assert "system_psi_reboot_required" in str(marker["when"]), (
        "the marker must follow the reboot-required fact"
    )
    assert task_module(clear, "ansible.builtin.file")["state"] == "absent", (
        "a satisfied host must lose the marker"
    )
    assert "not system_psi_reboot_required" in str(clear["when"]), (
        "the marker may only be cleared when no reboot is pending"
    )
    assert find_yaml_task(psi_tasks, "Warn that a reboot is required for PSI"), (
        "the operator must see a message"
    )


def test_marker_lives_on_a_volatile_filesystem() -> None:
    """``/run`` is cleared at boot, so the marker cannot outlive the reboot."""
    variables = load_yaml_mapping(ROLE_DIR / "vars/main.yml")

    assert str(variables["system_psi_reboot_marker"]).startswith("/run/"), (
        "a path outside /run would survive the reboot it announces"
    )
