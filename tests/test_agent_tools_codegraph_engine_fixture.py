"""Self-tests for the CodeGraph engine fixture-owned boundary.

The released-engine behaviour matrix in
``test_agent_tools_codegraph_engine_exclusions_behaviour`` proves the role
outcome for absent and present fixture units. These tests prove the boundary
itself: the reviewed tasks are pinned, drift and unreviewed host paths are
refused, escaping fixture paths are refused, and copied handlers cannot
bypass the task checks.
"""

from __future__ import annotations

import dataclasses
import shutil
import typing as typ
from pathlib import Path

import pytest
import yaml
from agent_tools_codegraph_engine_fixture import (
    ENGINE_ROLE_SOURCE,
    build_engine_fixture,
)
from agent_tools_codegraph_engine_pins import (
    ENGINE_TASK_FILE,
    GUARD_MARKER,
    EngineFixtureError,
)


def _role_copy(tmp_path: Path) -> Path:
    """Copy the role so a test can mutate its tasks without touching the repo."""
    source = tmp_path / "source-role"
    shutil.copytree(
        ENGINE_ROLE_SOURCE,
        source,
        ignore=shutil.ignore_patterns("molecule"),
    )
    return source


def _load_tasks(role: Path, name: str) -> list[dict[str, object]]:
    """Load one task file from a test role copy."""
    return yaml.safe_load((role / "tasks" / name).read_text(encoding="utf-8"))


def _save_tasks(role: Path, name: str, tasks: list[dict[str, object]]) -> None:
    """Write one task file back to a test role copy."""
    (role / "tasks" / name).write_text(
        yaml.safe_dump(tasks, sort_keys=False), encoding="utf-8"
    )


def _task(tasks: list[dict[str, object]], name: str) -> dict[str, object]:
    """Return the single named task from a parsed task list."""
    return next(task for task in tasks if task.get("name") == name)


def _module(task: dict[str, object], action: str) -> dict[str, object]:
    """Return one task's action arguments as a mapping."""
    return typ.cast("dict[str, object]", task[action])


def _rewrite_task(
    role: Path,
    task_file: str,
    name: str,
    update: dict[str, object],
) -> None:
    """Merge *update* into one named task and save the file."""
    tasks = _load_tasks(role, task_file)
    _task(tasks, name).update(update)
    _save_tasks(role, task_file, tasks)


def test_the_real_overlay_redirects_and_guards(tmp_path: Path) -> None:
    """The reviewed observations are redirected and every other write is a guard."""
    fixture = build_engine_fixture(tmp_path)
    tasks = _load_tasks(fixture.role_directory, ENGINE_TASK_FILE)
    stat = _task(tasks, "Check the CodeGraph engine system unit file")
    handoff = _task(tasks, "Stop and disable the CodeGraph engine service")
    staging = _task(tasks, "Install the CodeGraph engine staging tools")
    memtotal = _task(tasks, "Read the host's exact memory total")
    pagesize = _task(tasks, "Read the host's page size")
    cgroup = _task(tasks, "Read the root cgroup's memory limit")
    argv = typ.cast(
        "list[object]", _module(pagesize, "ansible.builtin.command")["argv"]
    )

    assert _module(stat, "ansible.builtin.stat")["path"] == str(fixture.engine_unit), (
        "the unit-file observation must read the fixture path"
    )
    assert _module(handoff, "ansible.builtin.systemd")["state"] == "stopped", (
        "the reviewed systemd hand-off must stay a real task"
    )
    assert _module(memtotal, "ansible.builtin.slurp")["src"] == str(fixture.meminfo), (
        "the memory total must read the fixture file"
    )
    assert _module(cgroup, "ansible.builtin.slurp")["src"] == str(
        fixture.cgroup_memory
    ), "the cgroup limit must read the fixture file"
    assert argv[0] == str(fixture.getconf), (
        "the page-size probe must run the fixture executable"
    )
    guard = str(_module(staging, "ansible.builtin.fail")["msg"])
    assert guard.startswith(GUARD_MARKER), (
        f"a host write must become a fail-closed guard; got {guard!r}"
    )
    assert staging.get("when") is not None, "a guard must retain the task condition"


def test_a_changed_pin_is_refused(tmp_path: Path) -> None:
    """A changed pinned register fails before any test can use the overlay."""
    role = _role_copy(tmp_path)
    _rewrite_task(
        role,
        ENGINE_TASK_FILE,
        "Check the CodeGraph engine system unit file",
        {"register": "agent_tools_unreviewed_fact"},
    )

    with pytest.raises(EngineFixtureError, match="register drifted"):
        build_engine_fixture(tmp_path / "run", role_source=role)


def test_a_host_path_in_an_unguarded_task_is_refused(tmp_path: Path) -> None:
    """A host path outside the pinned tasks fails the boundary scan."""
    role = _role_copy(tmp_path)
    tasks = _load_tasks(role, ENGINE_TASK_FILE)
    tasks.append({
        "name": "Reach a host path without a guard",
        "ansible.builtin.debug": {"msg": "/etc/systemd/system/decoy.service"},
    })
    _save_tasks(role, ENGINE_TASK_FILE, tasks)

    with pytest.raises(EngineFixtureError, match="names host path"):
        build_engine_fixture(tmp_path / "run", role_source=role)


def test_an_unreviewed_action_is_guarded(tmp_path: Path) -> None:
    """An action outside the allowlist cannot reach the host, prefixed or bare."""
    role = _role_copy(tmp_path)
    tasks = _load_tasks(role, ENGINE_TASK_FILE)
    escapes: list[dict[str, object]] = [
        {
            "name": "Prefixed shell escape",
            "ansible.builtin.shell": "touch /tmp/codegraph-fixture-escape",
        },
        {
            "name": "Bare shell escape",
            "shell": "touch /tmp/codegraph-fixture-escape",
        },
    ]
    tasks.extend(escapes)
    _save_tasks(role, ENGINE_TASK_FILE, tasks)

    fixture = build_engine_fixture(tmp_path / "run", role_source=role)
    rewritten = _load_tasks(fixture.role_directory, ENGINE_TASK_FILE)

    for name in ("Prefixed shell escape", "Bare shell escape"):
        guarded = _task(rewritten, name)
        assert "ansible.builtin.fail" in guarded, (
            f"{name} must become a fail-closed guard"
        )
        assert "shell" not in guarded, f"{name} must not keep an executable action"
        assert "ansible.builtin.shell" not in guarded, (
            f"{name} must not keep its prefixed action"
        )


@dataclasses.dataclass(frozen=True, slots=True)
class _IncludeCase:
    """One include form the boundary must refuse."""

    action: str
    value: object
    include_args: dict[str, object] | None
    message: str


_INCLUDE_CASES = [
    pytest.param(
        _IncludeCase(
            "ansible.builtin.include_tasks",
            "unreviewed.yml",
            None,
            "unreviewed include target",
        ),
        id="prefixed-string",
    ),
    pytest.param(
        _IncludeCase(
            "include_tasks", "unreviewed.yml", None, "unreviewed include target"
        ),
        id="bare-string",
    ),
    pytest.param(
        _IncludeCase(
            "ansible.builtin.include_tasks",
            {"file": "codegraph_liveness.yml", "_raw_params": "unreviewed.yml"},
            None,
            "unreviewed include target",
        ),
        id="dual-target",
    ),
    pytest.param(
        _IncludeCase(
            "ansible.builtin.include_tasks",
            None,
            {"file": "unreviewed.yml"},
            "unreviewed include target",
        ),
        id="prefixed-task-args",
    ),
    pytest.param(
        _IncludeCase(
            "include_tasks",
            None,
            {"file": "unreviewed.yml"},
            "unreviewed include target",
        ),
        id="bare-task-args",
    ),
    pytest.param(
        _IncludeCase("ansible.builtin.include_tasks", {}, None, "names no target"),
        id="prefixed-targetless",
    ),
]


@pytest.mark.parametrize("case", _INCLUDE_CASES)
def test_an_unreviewed_include_form_is_refused(
    tmp_path: Path, case: _IncludeCase
) -> None:
    """Every include form is walked or refused before the role runs."""
    role = _role_copy(tmp_path)
    tasks = _load_tasks(role, ENGINE_TASK_FILE)
    include: dict[str, object] = {"name": "Include a boundary", case.action: case.value}
    if case.include_args is not None:
        include["args"] = case.include_args
    tasks.append(include)
    _save_tasks(role, ENGINE_TASK_FILE, tasks)
    (role / "tasks/unreviewed.yml").write_text("- name: Noop\n", encoding="utf-8")

    with pytest.raises(EngineFixtureError, match=case.message):
        build_engine_fixture(tmp_path / "run", role_source=role)


def test_an_escaping_fixture_root_is_refused(tmp_path: Path) -> None:
    """A symlinked fixture root cannot redirect seeded files outside the test."""
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    (tmp_path / "codegraph-engine-fixture").symlink_to(outside)

    with pytest.raises(EngineFixtureError, match="resolves outside"):
        build_engine_fixture(tmp_path)


@pytest.mark.parametrize("handler_name", ["main.yml", "main.yaml", "main"])
def test_a_handler_file_is_refused(tmp_path: Path, handler_name: str) -> None:
    """A copied handler cannot bypass the checks applied to tasks."""
    role = _role_copy(tmp_path)
    tasks = _load_tasks(role, ENGINE_TASK_FILE)
    tasks.append({
        "name": "Notify an unreviewed handler",
        "ansible.builtin.debug": {"msg": "notify"},
        "notify": "Read a host path",
    })
    _save_tasks(role, ENGINE_TASK_FILE, tasks)
    handlers = role / "handlers"
    handlers.mkdir()
    (handlers / handler_name).write_text(
        "- name: Read a host path\n"
        "  ansible.builtin.debug:\n"
        "    msg: /etc/systemd/system/decoy.service\n",
        encoding="utf-8",
    )

    with pytest.raises(EngineFixtureError, match="handler files are not modelled"):
        build_engine_fixture(tmp_path / "run", role_source=role)
