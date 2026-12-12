"""Check-mode activation reports the archive timer instead of aborting.

Check mode has not written the timer's unit file, so the systemd module would
fail its missing-unit check. The production tasks report the planned enablement
and skip the mutation instead.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from admission_package_install import (
    ADMISSION_ROLE,
    _disposable_collection,
    _harness,
    role_defaults,
    task_named,
)
from test_admission_install_check_mode import _event_files

ACTIVATE_TASKS = ADMISSION_ROLE / "tasks/activate.yml"
PLAN_TASK = "Report the unread outcome archive timer enablement in check mode"
ENABLE_TASK = "Enable and start the outcome archive timer"


def test_check_mode_reports_and_skips_the_timer_enablement(tmp_path: Path) -> None:
    """A check run reports the plan and never calls the systemd module."""
    task_list = tmp_path / "activate-check.yml"
    task_list.write_text(
        yaml.safe_dump([
            task_named(ACTIVATE_TASKS, PLAN_TASK),
            task_named(ACTIVATE_TASKS, ENABLE_TASK),
        ]),
        encoding="utf-8",
    )
    collections = _disposable_collection(tmp_path, "activate_check", (task_list,), [])
    harness = _harness(tmp_path, "activate_check", collections)

    result = harness.check({
        **role_defaults(),
        "admission_uid": {"stdout": "4242"},
        "admission_cache_outcomes_archive_enabled": True,
    })

    assert result.is_successful(), result
    assert result.changed_count == 0, "check mode must not claim a change"
    skipped = {
        str(event.get("event_data", {}).get("task", ""))
        for path in _event_files(tmp_path / "runner")
        if (event := json.loads(path.read_text(encoding="utf-8"))).get("event")
        == "runner_on_skipped"
    }
    assert ENABLE_TASK in skipped, "check mode must skip the systemd enablement"
