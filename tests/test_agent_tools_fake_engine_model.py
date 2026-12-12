"""Contract tests for the strict fake engine model.

The boundary self-tests in ``test_agent_tools_codegraph_engine_fixture`` prove
the overlay; these tests drive the fake ``systemctl`` directly to prove that
the fixture-owned engine model refuses absent, unmodelled and user-scope
commands without changing persisted state.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from agent_tools_fake_systemctl import (
    ENGINE_LIVENESS_TIMER,
    ENGINE_UNIT,
    FAKE_SYSTEMCTL_LOG_ENV,
    FAKE_SYSTEMCTL_STATE_ENV,
    FAKE_SYSTEMCTL_STATE_FILE,
    FakeEngineModel,
    FakeSystemctlOptions,
)
from agent_tools_fake_systemctl_factory import (
    read_systemctl_state,
    read_systemctl_violations,
    write_fake_systemctl,
)


def _strict_fake(
    tmp_path: Path,
    *,
    present: bool,
    initial_states: dict[str, dict[str, object]] | None = None,
) -> tuple[Path, dict[str, str], Path]:
    """Install a strict fake manager and seed the requested unit files."""
    fixture_root = tmp_path / "fixture"
    units = {
        ENGINE_UNIT: fixture_root / ENGINE_UNIT,
        ENGINE_LIVENESS_TIMER: fixture_root / ENGINE_LIVENESS_TIMER,
    }
    if present:
        fixture_root.mkdir(parents=True, exist_ok=True)
        for path in units.values():
            path.write_text("[Service]\nExecStart=/bin/true\n", encoding="utf-8")
    fake_bin = tmp_path / "fake-bin"
    log_path = tmp_path / "systemctl.jsonl"
    violations = tmp_path / "violations.jsonl"
    write_fake_systemctl(
        fake_bin,
        log_path,
        options=FakeSystemctlOptions(
            engine_model=FakeEngineModel(
                unit_files={name: str(path) for name, path in units.items()},
                violations_log=str(violations),
                initial_states=initial_states,
            )
        ),
    )
    environment = {
        **os.environ,
        FAKE_SYSTEMCTL_LOG_ENV: str(log_path),
        FAKE_SYSTEMCTL_STATE_ENV: str(fake_bin / FAKE_SYSTEMCTL_STATE_FILE),
    }
    return fake_bin, environment, violations


def _invoke(
    fake_bin: Path,
    environment: dict[str, str],
    *args: str,
) -> subprocess.CompletedProcess[str]:
    """Run the installed fake manager with *args*."""
    return subprocess.run(
        [sys.executable, str(fake_bin / "systemctl"), *args],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_present_unit_transitions_are_persisted(tmp_path: Path) -> None:
    """A present fixture unit reports loaded and keeps its transitions."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=True)

    shown = _invoke(fake_bin, environment, "show", ENGINE_UNIT)
    assert "LoadState=loaded" in shown.stdout, shown.stderr
    assert "UnitFileState=enabled" in shown.stdout, shown.stderr
    disabled_unit = _invoke(fake_bin, environment, "disable", ENGINE_UNIT)
    assert disabled_unit.returncode == 0, (
        f"disable fails: {disabled_unit.stdout}{disabled_unit.stderr}"
    )
    disabled = _invoke(fake_bin, environment, "is-enabled", ENGINE_UNIT, "-l")
    assert disabled.returncode == 1, disabled.stdout + disabled.stderr
    assert "disabled" in disabled.stdout, disabled.stdout
    stopped_unit = _invoke(fake_bin, environment, "stop", ENGINE_UNIT)
    assert stopped_unit.returncode == 0, (
        f"stop fails: {stopped_unit.stdout}{stopped_unit.stderr}"
    )
    stopped = _invoke(fake_bin, environment, "show", ENGINE_UNIT)
    assert "ActiveState=inactive" in stopped.stdout, stopped.stdout
    assert "UnitFileState=disabled" in stopped.stdout, stopped.stdout
    assert not violations.exists(), "a modelled run must record no violation"


def test_a_command_naming_an_unmodelled_unit_is_refused_whole(
    tmp_path: Path,
) -> None:
    """An unmodelled target cannot ride along with a modelled one."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=True)

    refused = _invoke(fake_bin, environment, "stop", ENGINE_UNIT, "unmodelled.service")

    assert refused.returncode != 0, "a mixed target list must be refused"
    shown = _invoke(fake_bin, environment, "show", ENGINE_UNIT)
    assert "ActiveState=active" in shown.stdout, (
        "the modelled unit must not transition before the whole set is validated"
    )
    recorded = read_systemctl_violations(violations)
    assert [entry["argv"] for entry in recorded] == [
        ["stop", ENGINE_UNIT, "unmodelled.service"]
    ], f"the mixed command must be recorded; got {recorded!r}"


def test_a_refusal_preserves_retired_state(tmp_path: Path) -> None:
    """A refused mixed command must not rewrite persisted state."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=True)
    disabled = _invoke(fake_bin, environment, "disable", ENGINE_UNIT)
    assert disabled.returncode == 0, disabled.stderr
    stopped = _invoke(fake_bin, environment, "stop", ENGINE_UNIT)
    assert stopped.returncode == 0, stopped.stderr
    state = read_systemctl_state(fake_bin)
    before = state["engine_units"]

    refused = _invoke(fake_bin, environment, "stop", ENGINE_UNIT, "unmodelled.service")

    assert refused.returncode != 0, "the mixed target list must be refused"
    after = read_systemctl_state(fake_bin)["engine_units"]
    assert after == before, "a refusal must not rewrite the persisted state"
    assert after == {ENGINE_UNIT: {"runtime": "inactive", "enabled": False}}, (
        f"the retired state must survive; got {after!r}"
    )
    recorded = read_systemctl_violations(violations)
    assert recorded[-1]["argv"] == [
        "stop",
        ENGINE_UNIT,
        "unmodelled.service",
    ], f"the refusal must be recorded; got {recorded!r}"


def test_a_user_scope_engine_command_is_refused(tmp_path: Path) -> None:
    """A user-scope call cannot reach the system engine model."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=True)
    runtime = f"/run/user/{os.getuid()}"
    user_environments = [
        {
            **environment,
            "XDG_RUNTIME_DIR": runtime,
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
        },
        {
            **environment,
            "XDG_RUNTIME_DIR": "/nonexistent",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent/bus",
        },
    ]

    for user_environment in user_environments:
        refused = _invoke(fake_bin, user_environment, "stop", "--user", ENGINE_UNIT)
        assert refused.returncode != 0, "a user-scope engine stop must be refused"

    shown = _invoke(fake_bin, environment, "show", ENGINE_UNIT)
    assert "ActiveState=active" in shown.stdout, (
        "the system engine must keep its runtime state"
    )
    recorded = read_systemctl_violations(violations)
    assert [entry["argv"] for entry in recorded] == [
        ["stop", "--user", ENGINE_UNIT],
        ["stop", "--user", ENGINE_UNIT],
    ], f"both user-scope calls must be recorded; got {recorded!r}"


def test_absent_unit_refuses_lifecycle_commands(tmp_path: Path) -> None:
    """An absent fixture unit is not found and its lifecycle is refused."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=False)

    state_path = fake_bin / FAKE_SYSTEMCTL_STATE_FILE
    before = state_path.read_bytes()
    shown = _invoke(fake_bin, environment, "show", ENGINE_UNIT)
    assert "LoadState=not-found" in shown.stdout, shown.stderr
    stopped = _invoke(fake_bin, environment, "stop", ENGINE_UNIT)
    assert stopped.returncode != 0, "an absent unit must not be stopped"
    assert "absent unit" in stopped.stderr, stopped.stderr
    unmodelled = _invoke(fake_bin, environment, "cat", ENGINE_UNIT)
    assert unmodelled.returncode != 0, "an unmodelled command must be refused"

    recorded = read_systemctl_violations(violations)
    assert [entry["argv"] for entry in recorded] == [
        ["stop", ENGINE_UNIT],
        ["cat", ENGINE_UNIT],
    ], f"both refusals must be recorded; got {recorded!r}"
    assert state_path.read_bytes() == before, (
        "absent-unit observations and refusals must not write state"
    )


def test_legacy_defaults_are_unchanged(tmp_path: Path) -> None:
    """A run without an engine model keeps the legacy fixed responses."""
    assert FakeSystemctlOptions().engine_model is None, (
        "the legacy default must not carry an engine model"
    )
    fake_bin = tmp_path / "fake-bin"
    write_fake_systemctl(fake_bin, tmp_path / "systemctl.jsonl")
    environment = {
        **os.environ,
        FAKE_SYSTEMCTL_LOG_ENV: str(tmp_path / "systemctl.jsonl"),
        FAKE_SYSTEMCTL_STATE_ENV: str(fake_bin / FAKE_SYSTEMCTL_STATE_FILE),
    }

    shown = _invoke(fake_bin, environment, "show", ENGINE_UNIT)

    assert "LoadState=loaded" in shown.stdout, shown.stderr
    assert "ActiveState=active" in shown.stdout, shown.stdout


def test_an_observation_does_not_rewrite_state(tmp_path: Path) -> None:
    """A read must not initialize or rewrite the persisted state file."""
    fake_bin, environment, _violations = _strict_fake(tmp_path, present=True)
    state_path = fake_bin / FAKE_SYSTEMCTL_STATE_FILE
    before = state_path.read_bytes()

    for argv in (
        ("show", ENGINE_UNIT),
        ("is-enabled", ENGINE_UNIT, "-l"),
        ("is-active", ENGINE_UNIT),
    ):
        result = _invoke(fake_bin, environment, *argv)
        assert result.returncode in {0, 1, 3}, result.stderr

    assert state_path.read_bytes() == before, "an observation must not rewrite state"


def test_a_refusal_after_the_unit_disappears_preserves_state(
    tmp_path: Path,
) -> None:
    """A refused transition must not reset state when the unit file vanishes."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=True)
    started = _invoke(fake_bin, environment, "start", ENGINE_UNIT)
    assert started.returncode == 0, started.stderr
    state_path = fake_bin / FAKE_SYSTEMCTL_STATE_FILE
    before = state_path.read_bytes()
    persisted = read_systemctl_state(fake_bin)["engine_units"]
    (tmp_path / "fixture" / ENGINE_UNIT).unlink()

    refused = _invoke(fake_bin, environment, "stop", ENGINE_UNIT)

    assert refused.returncode != 0, "an absent unit must be refused"
    assert state_path.read_bytes() == before, "a refusal must not rewrite state"
    assert read_systemctl_state(fake_bin)["engine_units"] == persisted, (
        "the persisted state must survive the refusal"
    )
    assert read_systemctl_violations(violations), "the refusal must be recorded"


def test_a_property_query_is_observed(tmp_path: Path) -> None:
    """The systemd property-query form resolves the single requested unit."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=True)

    shown = _invoke(fake_bin, environment, "show", "-p", "ActiveState", ENGINE_UNIT)

    assert shown.returncode == 0, shown.stderr
    assert shown.stdout.splitlines() == ["ActiveState=active"], shown.stdout
    assert not violations.exists(), "a modelled query must record no violation"


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(("stop", ENGINE_UNIT, "--bogus"), id="unknown-option"),
        pytest.param(("daemon-reload", "--bogus"), id="reload-extra-argument"),
    ],
)
def test_an_unmodelled_argument_is_refused(
    tmp_path: Path, argv: tuple[str, ...]
) -> None:
    """An unmodelled argument refuses the command without transitioning."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=True)
    state_path = fake_bin / FAKE_SYSTEMCTL_STATE_FILE
    before = state_path.read_bytes()

    refused = _invoke(fake_bin, environment, *argv)

    assert refused.returncode != 0, "an unmodelled argument must be refused"
    assert state_path.read_bytes() == before, "the refusal must not change state"
    recorded = read_systemctl_violations(violations)
    assert recorded[-1]["argv"] == list(argv), (
        f"the refusal must be recorded; got {recorded!r}"
    )


def test_a_legacy_user_query_still_answers(tmp_path: Path) -> None:
    """The Lody user query keeps its legacy response under an engine model."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=True)
    runtime = f"/run/user/{os.getuid()}"
    home = tmp_path / "home"
    home.mkdir()
    user_environment = {
        **environment,
        "HOME": str(home),
        "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
    }

    result = _invoke(
        fake_bin,
        user_environment,
        "--user",
        "show",
        "lody-daemon.service",
        "--property=TasksMax,DropInPaths",
    )

    assert result.returncode == 0, result.stderr
    assert "TasksMax=" in result.stdout, result.stdout
    assert not violations.exists(), "a legacy user query is not a violation"


def test_configured_initial_state_is_reported(tmp_path: Path) -> None:
    """The model reports the configured initial state without writing it."""
    fake_bin, environment, _violations = _strict_fake(
        tmp_path,
        present=True,
        initial_states={
            ENGINE_UNIT: {"runtime": "inactive", "enabled": False},
        },
    )
    state_path = fake_bin / FAKE_SYSTEMCTL_STATE_FILE
    before = state_path.read_bytes()

    shown = _invoke(fake_bin, environment, "show", ENGINE_UNIT)

    assert "ActiveState=inactive" in shown.stdout, shown.stdout
    assert "UnitFileState=disabled" in shown.stdout, shown.stdout
    assert state_path.read_bytes() == before, (
        "an observation must not persist the configured defaults"
    )


def test_a_user_scope_call_for_an_unknown_unit_is_refused(
    tmp_path: Path,
) -> None:
    """An unmodelled user-scope target is a violation, not a silent success."""
    fake_bin, environment, violations = _strict_fake(tmp_path, present=True)
    runtime = f"/run/user/{os.getuid()}"
    user_environment = {
        **environment,
        "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
    }

    refused = _invoke(
        fake_bin, user_environment, "--user", "stop", "unexpected.service"
    )

    assert refused.returncode != 0, "an unknown user target must be refused"
    recorded = read_systemctl_violations(violations)
    assert recorded[-1]["argv"] == [
        "--user",
        "stop",
        "unexpected.service",
    ], f"the refusal must be recorded; got {recorded!r}"
