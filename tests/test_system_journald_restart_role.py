"""Contract tests for the system role's journald restart handler."""

from __future__ import annotations

from pathlib import Path

from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
RESTART_TASKS = ROLE_DIR / "tasks/journald_restart.yml"
HANDLERS = ROLE_DIR / "handlers/main.yml"

HANDLER_NAME = "Restart systemd-journald after a retention change"
PROBE_TASK = "Check whether systemd-journald is active"
UNIT_FILES = (
    "journald_service_state.yml",
    "journald_activation_action.yml",
    "journald_activation_decision.yml",
    "journald_activation_finalize.yml",
)


def test_journald_handler_includes_the_production_restart_tasks() -> None:
    """The handler delegates to the restart entry point."""
    handlers = load_yaml_tasks(HANDLERS)
    handler = find_yaml_task(handlers, HANDLER_NAME)
    assert handler.get("ansible.builtin.include_tasks") == "journald_restart.yml", (
        "the handler must load the production restart task file"
    )


def test_journald_restart_entry_point_includes_the_units_in_order() -> None:
    """The restart entry point keeps the units visible and ordered."""
    tasks = load_yaml_tasks(RESTART_TASKS)
    assert [task.get("ansible.builtin.include_tasks") for task in tasks] == [
        "journald_service_state.yml",
        "journald_activation_action.yml",
        "journald_activation_decision.yml",
        "journald_activation_finalize.yml",
    ], "the restart entry point must include the probe, action, decision and finish"
    for unit in UNIT_FILES:
        assert (ROLE_DIR / "tasks" / unit).is_file(), unit


def test_the_service_state_probe_is_read_only() -> None:
    """The probe tolerates an inactive unit and reports no change."""
    tasks = load_yaml_tasks(ROLE_DIR / "tasks/journald_service_state.yml")
    probe = find_yaml_task(tasks, PROBE_TASK)
    assert task_module(probe, "ansible.builtin.command") == {
        "argv": ["systemctl", "is-active", "systemd-journald.service"]
    }, "the probe must ask the running manager for the journal unit"
    assert probe["changed_when"] is False, "a probe must not report a change"
    assert probe["failed_when"] is False, "an inactive unit must not fail the run"
