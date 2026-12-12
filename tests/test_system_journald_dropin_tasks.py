"""Contract tests for the journald task entry point and its units."""

from __future__ import annotations

from pathlib import Path

from test_yaml_task_utils import load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
JOURNALD_TASKS = ROLE_DIR / "tasks/journald.yml"
UNIT_FILES = (
    "journald_validate.yml",
    "journald_marker.yml",
    "journald_persist.yml",
)


def test_journald_entry_point_includes_the_units_in_order() -> None:
    """The role entry point stays a short, ordered include list."""
    tasks = load_yaml_tasks(JOURNALD_TASKS)
    assert [task.get("ansible.builtin.include_tasks") for task in tasks] == [
        "journald_validate.yml",
        "journald_marker.yml",
        "journald_persist.yml",
    ], "the entry point must include validation, marker and persistence units"


def test_journald_units_and_template_exist() -> None:
    """Each included unit and the managed template are present."""
    for unit in UNIT_FILES:
        assert (ROLE_DIR / "tasks" / unit).is_file(), unit
    assert (ROLE_DIR / "templates/60-dev-env-retention.conf.j2").is_file(), (
        "the managed template must exist"
    )
