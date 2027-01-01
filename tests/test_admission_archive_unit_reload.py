"""A deferred run must not leave the manager firing an obsolete archive unit.

The archive units are written even when activation is deferred. A timer that an
earlier run enabled keeps firing, and the user manager starts the definition it
loaded last, not the one on disk, until something reloads it.
"""

from __future__ import annotations

import json
import os
import typing as typ

import pytest
from admission_archive_timer_fixtures import (
    SERVICE,
    TIMER,
    _calls,
    _harness,
)
from admission_package_install import ADMISSION_ROLE, role_defaults, write_uv_stub
from admission_systemctl_stub import write_delegating_systemctl
from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig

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
        "admission_archive_reload_uid": "1000",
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
        "admission_archive_reload_uid": "1000",
    })

    assert result.is_successful(), result
    assert _calls(calls) == [], "check mode must not query or reload"


_RECORDER = """#!/usr/bin/env python3
import json
import os
import pathlib
import sys

arguments = sys.argv[1:]
unit = pathlib.Path({unit!r})
with pathlib.Path({log!r}).open("a", encoding="utf-8") as stream:
    stream.write(json.dumps([arguments, unit.exists()]) + "\\n")
if "--property=NeedDaemonReload" in arguments:
    print("no\\n\\nyes")
    raise SystemExit(0)
os.execv({delegate!r}, [{delegate!r}, *arguments])
"""


def test_the_role_reloads_when_activation_is_deferred(tmp_path: Path) -> None:
    """The whole role asks, then reloads, before the supervisor's unit exists."""
    home = tmp_path / "home"
    log = tmp_path / "calls.jsonl"
    socket = tmp_path / "private"
    socket.touch()
    recorder = tmp_path / "recorder"
    recorder.mkdir()
    stub = recorder / "systemctl"
    stub.write_text(
        _RECORDER.format(
            unit=str(home / ".config/systemd/user/buildlimits-supervisor.service"),
            log=str(log),
            delegate=str(write_delegating_systemctl(tmp_path) / "systemctl"),
        ),
        encoding="utf-8",
    )
    stub.chmod(0o755)
    harness = RoleHarness(
        tmp_path / "runner",
        "df12.buildlimits.admission",
        config=RoleHarnessConfig(
            collections_path=REPO_ROOT / "ansible/ansible_collections",
            extra_envvars={"PATH": f"{recorder}{os.pathsep}{os.environ['PATH']}"},
        ),
    )

    result = harness.converge({
        "admission_home": str(home),
        "admission_uv": str(write_uv_stub(home)),
        "admission_activate": False,
        "admission_manager_socket": str(socket),
        "ansible_env": {"HOME": str(home), "PATH": "/usr/bin:/bin"},
    })

    assert result.is_successful(), result
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    arguments = [call for call, _ in calls]
    asked = arguments.index(_QUERY)
    assert calls[asked + 1] == [_RELOAD, False], (
        "the reload follows the answer and precedes the supervisor's unit"
    )
