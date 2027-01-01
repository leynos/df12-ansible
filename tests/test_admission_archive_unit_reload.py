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

    from role_harness import RoleResult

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


def _run(
    tmp_path: Path, scenario: dict[str, object], *, socket: bool
) -> tuple[RoleResult, list[list[str]]]:
    """Run the reload tasks with or without the manager's private socket."""
    harness, calls = _harness(tmp_path, scenario, RELOAD_TASKS)
    path = tmp_path / "private"
    if socket:
        path.touch()

    result = harness.converge({
        **role_defaults(),
        "admission_archive_timer_uid": {"stdout": "1000"},
        "admission_manager_socket": str(path),
    })

    return result, _calls(calls)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        pytest.param("yes\n\nno", [_QUERY, _RELOAD], id="service-changed"),
        pytest.param("no\n\nyes", [_QUERY, _RELOAD], id="timer-changed"),
        pytest.param("no\n\nno", [_QUERY], id="already-loaded"),
    ],
)
def test_only_an_obsolete_definition_is_reloaded(
    tmp_path: Path, answer: str, expected: list[list[str]]
) -> None:
    """The manager is reloaded when it holds an older unit than the disk."""
    result, calls = _run(tmp_path, {"need_reload": answer}, socket=True)

    assert result.is_successful(), result
    assert calls == expected, "unexpected systemctl calls"


def test_an_absent_manager_is_not_asked(tmp_path: Path) -> None:
    """No socket and no process: the manager reads the files when it starts."""
    result, calls = _run(tmp_path, {"need_reload_rc": 1}, socket=False)

    assert result.is_successful(), result
    assert calls == [], "there is no manager to ask"


@pytest.mark.parametrize(
    ("scenario", "socket"),
    [
        pytest.param({"need_reload_rc": 124}, True, id="timeout"),
        pytest.param({"need_reload_rc": 1}, True, id="error"),
        pytest.param({"need_reload": "maybe\n\nno"}, True, id="garbage"),
        pytest.param({"need_reload": ""}, True, id="no-answer"),
        pytest.param(
            {"need_reload_rc": 1, "manager_process_rc": 0},
            False,
            id="unlinked-socket",
        ),
    ],
)
def test_an_unanswered_query_fails_closed(
    tmp_path: Path, scenario: dict[str, object], *, socket: bool
) -> None:
    """A live timer may keep the old unit, so silence is not absence."""
    result, calls = _run(tmp_path, scenario, socket=socket)

    assert not result.is_successful(), "the run must fail"
    assert calls == [_QUERY], "nothing is reloaded"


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
