"""Behaviour tests for the Lody daemon task-limit drop-in.

The suite applies the ``agent_tools`` role through the shared fake-service
harness. It protects drop-in rendering and precedence, the effective-value
guard, reload-only updates, and the existing Lody lifecycle boundaries.
"""

import dataclasses
from pathlib import Path

import pytest
from test_agent_tools_service_utils import (
    AgentToolsRoleRunConfig,
    read_logged_argv,
    run_agent_tools_role,
)

LODY_UNIT = "lody-daemon.service"
TASKS_MAX_VARIABLE = "agent_tools_lody_daemon_tasks_max"
TASKS_MAX_DROPIN = Path(
    ".config/systemd/user/lody-daemon.service.d/zz-agent-tools-tasks-max.conf"
)
OVERRIDE_DROPIN = Path(".config/systemd/user/lody-daemon.service.d/override.conf")
UNIT_FILE = Path(".config/systemd/user/lody-daemon.service")
RELOAD_CALL = ["--user", "daemon-reload"]
RESTART_CALL = ["--user", "restart", LODY_UNIT]
START_CALL = ["--user", "start", LODY_UNIT]
TASKS_MAX_SHOW_CALL = [
    "--user",
    "show",
    LODY_UNIT,
    "--property=TasksMax,DropInPaths",
]


@dataclasses.dataclass(frozen=True, slots=True)
class _Run:
    """Overrides for one authenticated Lody service converge."""

    tasks_max: object | None = None
    extra_variables: tuple[tuple[str, object], ...] = ()
    auth_marker: str = "behaviour-marker"

    def variables(self) -> tuple[tuple[str, object], ...]:
        """Return task-limit and extra play variables for this run."""
        values = list(self.extra_variables)
        if self.tasks_max is not None:
            values.append((TASKS_MAX_VARIABLE, self.tasks_max))
        return tuple(values)


def _config(
    run_dir: Path, home_dir: Path, run: _Run | None = None
) -> AgentToolsRoleRunConfig:
    """Return an authenticated Lody run configuration."""
    overrides = run or _Run()
    return AgentToolsRoleRunConfig(
        tmp_path=run_dir,
        home_dir=home_dir,
        role_tasks_from="lody_daemon.yml",
        lody_enabled=True,
        include_auth_token=True,
        auth_marker=overrides.auth_marker,
        extra_variables=overrides.variables(),
    )


def _converge(config: AgentToolsRoleRunConfig) -> list[list[str]]:
    """Apply the role, require success, and return systemctl calls."""
    result = run_agent_tools_role(config)
    assert result.returncode == 0, result.stderr + result.stdout
    return read_logged_argv(config.tmp_path / "systemctl.jsonl")


def _task_limit_show_was_called(calls: list[list[str]]) -> bool:
    """Return whether the effective TasksMax guard queried systemd."""
    return TASKS_MAX_SHOW_CALL in calls


def _assert_output_contains(output: str, expected: tuple[str, ...]) -> None:
    """Assert that output contains every expected diagnostic fragment."""
    missing = tuple(fragment for fragment in expected if fragment not in output)
    assert not missing, f"output is missing expected diagnostic fragments: {missing!r}"


def test_default_task_limit_is_rendered_in_a_dedicated_dropin(
    tmp_path: Path,
) -> None:
    """Keep the default task cap out of the main unit file."""
    home_dir = tmp_path / "home"
    config = _config(tmp_path, home_dir)

    calls = _converge(config)

    dropin_text = (home_dir / TASKS_MAX_DROPIN).read_text(encoding="utf-8")
    assert "[Service]" in dropin_text.splitlines(), "drop-in lacks a Service section"
    assert "TasksMax=16384" in dropin_text.splitlines(), (
        "default TasksMax was not rendered"
    )
    unit_text = (home_dir / UNIT_FILE).read_text(encoding="utf-8")
    assert "TasksMax=" not in unit_text, "TasksMax leaked into the main unit"
    assert _task_limit_show_was_called(calls), "effective TasksMax was not checked"


@pytest.mark.parametrize("tasks_max", [24576, "infinity"], ids=("custom", "infinity"))
def test_non_default_task_limits_are_rendered_and_guarded(
    tmp_path: Path,
    tasks_max: int | str,
) -> None:
    """Allow custom finite and unlimited inventory values."""
    home_dir = tmp_path / "home"
    config = _config(tmp_path, home_dir, _Run(tasks_max=tasks_max))

    calls = _converge(config)

    assert f"TasksMax={tasks_max}" in (home_dir / TASKS_MAX_DROPIN).read_text(
        encoding="utf-8"
    ), f"TasksMax={tasks_max} was not rendered"
    assert _task_limit_show_was_called(calls), "effective task limit was not checked"


def test_empty_task_limit_removes_the_dropin_and_skips_the_guard(
    tmp_path: Path,
) -> None:
    """Remove the managed file when the operator opts out."""
    home_dir = tmp_path / "home"
    dropin = home_dir / TASKS_MAX_DROPIN
    dropin.parent.mkdir(parents=True)
    dropin.write_text("[Service]\nTasksMax=8192\n", encoding="utf-8")

    calls = _converge(_config(tmp_path, home_dir, _Run(tasks_max="")))

    assert not dropin.exists(), "empty task limit left the managed drop-in behind"
    assert not _task_limit_show_was_called(calls), "empty task limit queried systemd"
    assert RELOAD_CALL in calls, "removing the managed drop-in did not reload systemd"


def test_unchanged_task_limit_converges_without_lifecycle_calls(
    tmp_path: Path,
) -> None:
    """Keep an unchanged daemon free of reload, restart, start, and login."""
    home_dir = tmp_path / "home"
    _converge(_config(tmp_path / "first", home_dir))

    second = _config(tmp_path / "second", home_dir)
    calls = _converge(second)

    assert RELOAD_CALL not in calls, "unchanged task limit triggered a reload"
    assert RESTART_CALL not in calls, "unchanged task limit restarted Lody"
    assert START_CALL not in calls, "unchanged task limit started Lody"
    assert read_logged_argv(second.tmp_path / "lody.jsonl") == [], (
        "unchanged task limit caused a Lody login"
    )
    assert _task_limit_show_was_called(calls), "effective task limit was not checked"


def test_task_limit_change_reloads_without_restarting_or_logging_in(
    tmp_path: Path,
) -> None:
    """Request a reload for the persistent drop-in without lifecycle work."""
    home_dir = tmp_path / "home"
    _converge(_config(tmp_path / "first", home_dir))

    second = _config(tmp_path / "second", home_dir, _Run(tasks_max=24576))
    calls = _converge(second)

    assert calls.count(RELOAD_CALL) == 1, (
        "task-limit change did not reload exactly once"
    )
    assert RESTART_CALL not in calls, "task-limit change restarted Lody"
    assert START_CALL not in calls, "task-limit change started Lody"
    assert read_logged_argv(second.tmp_path / "lody.jsonl") == [], (
        "task-limit change caused a Lody login"
    )
    assert _task_limit_show_was_called(calls), "effective changed limit was not checked"


def test_local_override_is_preserved_byte_for_byte(tmp_path: Path) -> None:
    """Leave unrelated operator resource settings untouched."""
    home_dir = tmp_path / "home"
    override = home_dir / OVERRIDE_DROPIN
    override.parent.mkdir(parents=True)
    original = b"[Service]\nTasksMax=8192\nCPUWeight=50\nMemoryHigh=2G\n"
    override.write_bytes(original)

    _converge(_config(tmp_path, home_dir))

    assert override.read_bytes() == original, "local override.conf was modified"
    assert "TasksMax=16384" in (home_dir / TASKS_MAX_DROPIN).read_text(
        encoding="utf-8"
    ), "managed drop-in does not contain the default task limit"


def test_effective_limit_conflict_fails_without_disclosing_the_token(
    tmp_path: Path,
) -> None:
    """Detect a later local assignment without rendering credentials."""
    sentinel = "lody-auth-sentinel-must-not-appear"
    home_dir = tmp_path / "home"
    later_dropin = home_dir / OVERRIDE_DROPIN.with_name("zzz-local.conf")
    later_dropin.parent.mkdir(parents=True)
    later_dropin.write_text(
        "[Service]\nTasksMax=8192\nCPUWeight=50\n", encoding="utf-8"
    )
    config = _config(
        tmp_path,
        home_dir,
        _Run(
            auth_marker=sentinel,
        ),
    )

    result = run_agent_tools_role(config)
    output = result.stdout + result.stderr

    assert result.returncode != 0, output
    _assert_output_contains(
        output,
        (
            "[lody-daemon-tasks-max-conflict]",
            "Expected TasksMax=16384",
            "TasksMax=8192",
            "DropInPaths=",
            "zzz-local.conf",
        ),
    )
    assert sentinel not in output, "conflict diagnostic leaked the authentication token"


@pytest.mark.parametrize("value", [0, "abc", -1, "25%"])
def test_invalid_task_limit_fails_before_managed_files_are_written(
    tmp_path: Path,
    value: object,
) -> None:
    """Reject invalid task limits before writing the unit or drop-in."""
    home_dir = tmp_path / "home"
    result = run_agent_tools_role(_config(tmp_path, home_dir, _Run(tasks_max=value)))
    output = result.stdout + result.stderr

    assert result.returncode != 0, output
    _assert_output_contains(
        output,
        ("[lody-daemon-invalid-tasks-max]",),
    )
    assert not (home_dir / UNIT_FILE).exists(), "invalid limit wrote the unit file"
    assert not (home_dir / TASKS_MAX_DROPIN).exists(), "invalid limit wrote the drop-in"


def test_unit_change_still_restarts_an_active_lody_daemon(tmp_path: Path) -> None:
    """Keep the existing restart path for a changed service unit."""
    home_dir = tmp_path / "home"
    unit = home_dir / UNIT_FILE
    unit.parent.mkdir(parents=True)
    unit.write_text("# stale unit\n", encoding="utf-8")

    config = _config(tmp_path, home_dir)
    calls = _converge(config)

    assert RELOAD_CALL in calls, "unit change did not reload systemd"
    assert RESTART_CALL in calls, "unit change did not restart the active daemon"
    assert START_CALL not in calls, "unit change started an already-active daemon"
    assert ["login", "--auth", "behaviour-marker"] in read_logged_argv(
        config.tmp_path / "lody.jsonl"
    ), "unit change skipped the existing Lody login"


def test_lody_package_change_still_restarts_without_reloading(
    tmp_path: Path,
) -> None:
    """Keep package-triggered login and restart independent of unit reload."""
    home_dir = tmp_path / "home"
    _converge(_config(tmp_path / "first", home_dir))

    package_change = [{"name": "lody", "changed": True}]
    second = _config(
        tmp_path / "second",
        home_dir,
        _Run(extra_variables=(("agent_tools_lody_package_results", package_change),)),
    )
    calls = _converge(second)

    assert RESTART_CALL in calls, "package change did not restart Lody"
    assert RELOAD_CALL not in calls, "package change triggered a user-manager reload"
    assert START_CALL not in calls, "package change started an already-active daemon"
    assert ["login", "--auth", "behaviour-marker"] in read_logged_argv(
        second.tmp_path / "lody.jsonl"
    ), "package change skipped the existing Lody login"
