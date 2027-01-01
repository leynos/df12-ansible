"""A deferred run must not leave the manager firing an obsolete archive unit.

The archive units are written even when activation is deferred. A timer that an
earlier run enabled keeps firing, and the user manager starts the definition it
loaded last, not the one on disk, until something reloads it.
"""

from __future__ import annotations

import typing as typ

import pytest
import yaml
from admission_archive_timer_fixtures import (
    MAIN_TASKS,
    SERVICE,
    TIMER,
    _calls,
    _harness,
)
from admission_package_install import ADMISSION_ROLE, role_defaults

if typ.TYPE_CHECKING:
    from pathlib import Path

RELOAD_TASKS = ADMISSION_ROLE / "tasks/archive_unit_reload.yml"
_QUERY = [
    "--user",
    "show",
    "--property=NeedDaemonReload",
    "--value",
    SERVICE,
    TIMER,
]
_RELOAD = ["--user", "daemon-reload"]


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        pytest.param(
            {"need_reload": "yes\n\nno"}, [_QUERY, _RELOAD], id="service-changed"
        ),
        pytest.param(
            {"need_reload": "no\n\nyes"}, [_QUERY, _RELOAD], id="timer-changed"
        ),
        pytest.param({"need_reload": "no\n\nno"}, [_QUERY], id="already-loaded"),
        pytest.param({"need_reload_rc": 1}, [_QUERY], id="no-manager"),
    ],
)
def test_only_an_obsolete_definition_is_reloaded(
    tmp_path: Path, scenario: dict[str, object], expected: list[list[str]]
) -> None:
    """The manager is reloaded when it holds an older unit than the disk."""
    harness, calls = _harness(tmp_path, scenario, RELOAD_TASKS)

    result = harness.converge({
        **role_defaults(),
        "admission_archive_timer_uid": {"stdout": "1000"},
    })

    assert result.is_successful(), result
    assert _calls(calls) == expected, "unexpected systemctl calls"


def test_check_mode_leaves_the_manager_alone(tmp_path: Path) -> None:
    """A preview has written no unit, so there is nothing to compare."""
    harness, calls = _harness(tmp_path, {"need_reload": "yes"}, RELOAD_TASKS)

    result = harness.check({
        **role_defaults(),
        "admission_archive_timer_uid": {"stdout": "1000"},
    })

    assert result.is_successful(), result
    assert _calls(calls) == [], "check mode must not query or reload"


def test_the_role_reloads_when_activation_is_deferred() -> None:
    """The check follows the written units, and only activation replaces it."""
    tasks = yaml.safe_load(MAIN_TASKS.read_text(encoding="utf-8"))
    included = [task.get("ansible.builtin.include_tasks") for task in tasks]
    position = included.index(RELOAD_TASKS.name)

    assert tasks[position]["when"] == "not (admission_activate | bool)", (
        "activation reloads the manager itself"
    )
    assert included.index("archive_timer.yml") < position, (
        "the retirement reads the owner's user id and may reload already"
    )
    assert position < included.index("units.yml"), (
        "the reload must come before the supervisor's units are written"
    )
