"""Behaviour tests for the engine entry point's index-exclusion gate.

The engine's entry point writes root-owned files under ``/opt`` and ``/etc``,
so its successful path is proved by the Molecule scenario and the render-level
suites. What an unprivileged harness can prove is the gate: an unsafe
exclusion list stops ``codegraph_engine.yml`` under its stable category before
the first task that would touch the host and before any service-manager call,
and a released engine neither validates nor reports the list.

Every case runs the reviewed overlay from
``agent_tools_codegraph_engine_fixture``. The unit-file observations and the
sudoers removal read fixture paths, so a provisioned controller cannot change
a result.
"""

import dataclasses
import re
import subprocess
from pathlib import Path

import pytest
from agent_tools_codegraph_engine_fixture import (
    CodegraphEngineFixture,
    build_engine_fixture,
    read_engine_state,
    read_engine_violations,
    seed_present_units,
    seed_sudoers,
)
from agent_tools_fake_systemctl import ENGINE_LIVENESS_TIMER, ENGINE_UNIT
from test_agent_tools_service_utils import (
    AgentToolsRoleRunConfig,
    read_logged_argv,
    run_agent_tools_role,
)

EXCLUDE_VARIABLE = "agent_tools_codegraph_daemon_exclude_dirs"
FAILURE_CATEGORY = "[codegraph-daemon-invalid-exclude-dirs]"
FIRST_WRITE_TASK = "Install the CodeGraph engine staging tools"
# Fact gathering asks the service manager for its version; that read-only probe
# precedes every role task and says nothing about the engine.
FACT_PROBE = ["--version"]
CALL_LOG = "systemctl.jsonl"
UNIT_STATES = ("absent", "present")
HANDOFF_CALLS = [
    ["daemon-reload"],
    ["show", ENGINE_UNIT],
    ["is-enabled", ENGINE_UNIT, "-l"],
    ["disable", ENGINE_UNIT],
    ["stop", ENGINE_UNIT],
    ["show", ENGINE_LIVENESS_TIMER],
    ["is-enabled", ENGINE_LIVENESS_TIMER, "-l"],
    ["disable", ENGINE_LIVENESS_TIMER],
]
SECOND_CONVERGE_CALLS = [
    ["daemon-reload"],
    ["show", ENGINE_UNIT],
    ["is-enabled", ENGINE_UNIT, "-l"],
    ["show", ENGINE_LIVENESS_TIMER],
    ["is-enabled", ENGINE_LIVENESS_TIMER, "-l"],
]
RETIRED_STATE = {
    ENGINE_UNIT: {"runtime": "inactive", "enabled": False},
    ENGINE_LIVENESS_TIMER: {"runtime": "inactive", "enabled": False},
}
UNSAFE_EXCLUSIONS = [
    pytest.param("target", id="string-not-list"),
    pytest.param({"target": True}, id="mapping-not-list"),
    pytest.param(["target dir"], id="space-splits-argument"),
    pytest.param(["%h"], id="systemd-specifier"),
    pytest.param(["$HOME"], id="variable-expansion"),
    pytest.param([".."], id="parent-directory"),
    pytest.param(["."], id="current-directory"),
    pytest.param(["-x"], id="leading-hyphen-flag"),
    pytest.param(["a/b"], id="path-not-basename"),
    pytest.param([""], id="empty-name"),
    pytest.param([7], id="non-string-entry"),
    pytest.param(["target\n"], id="trailing-newline"),
    pytest.param(None, id="null-not-list"),
    pytest.param(7, id="number-not-list"),
]


@dataclasses.dataclass(frozen=True, slots=True)
class _RunOptions:
    """Options that vary one fixture-owned role run."""

    manage: bool
    unit_state: str
    verbose: bool = False
    check_mode: bool = False
    preserve_state: bool = False
    initial_states: dict[str, dict[str, object]] | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class _RoleRun:
    """One completed role run and the fixture state observed before it."""

    fixture: CodegraphEngineFixture
    result: subprocess.CompletedProcess[str]
    calls: list[list[str]]
    unit_bytes: dict[str, bytes]
    sudoers_bytes: bytes


def _fixture(tmp_path: Path, unit_state: str) -> CodegraphEngineFixture:
    """Build the overlay and seed the requested fixture unit state."""
    fixture = build_engine_fixture(tmp_path)
    if unit_state == "present":
        seed_present_units(fixture)
    seed_sudoers(fixture)
    return fixture


def _config(
    tmp_path: Path,
    fixture: CodegraphEngineFixture,
    exclude_dirs: object,
    options: _RunOptions,
) -> AgentToolsRoleRunConfig:
    """Return the harness configuration for one fixture-owned run."""
    return AgentToolsRoleRunConfig(
        tmp_path=tmp_path,
        home_dir=tmp_path / "home",
        role_tasks_from="codegraph_engine.yml",
        manage_codegraph_daemon=options.manage,
        verbose=options.verbose,
        check_mode=options.check_mode,
        engine_fixture=fixture,
        preserve_systemctl_state=options.preserve_state,
        engine_initial_states=options.initial_states,
        extra_variables=(
            ("agent_tools_home", str(tmp_path / "home")),
            (EXCLUDE_VARIABLE, exclude_dirs),
        ),
    )


def _execute(
    config: AgentToolsRoleRunConfig,
    *,
    skip_calls: int = 0,
) -> tuple[subprocess.CompletedProcess[str], list[list[str]]]:
    """Run one configured play and return its result and new manager calls."""
    result = run_agent_tools_role(config)
    calls = read_logged_argv(config.tmp_path / CALL_LOG)[skip_calls:]
    return result, [call for call in calls if call != FACT_PROBE]


def _run(
    tmp_path: Path,
    exclude_dirs: object,
    options: _RunOptions,
) -> _RoleRun:
    """Build the fixture, capture its bytes, and run the role."""
    fixture = _fixture(tmp_path, options.unit_state)
    before = fixture.unit_bytes
    sudoers_before = fixture.sudoers.read_bytes()
    config = _config(tmp_path, fixture, exclude_dirs, options)
    result, calls = _execute(config)
    return _RoleRun(
        fixture=fixture,
        result=result,
        calls=calls,
        unit_bytes=before,
        sudoers_bytes=sudoers_before,
    )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    """Return the play's combined output."""
    return result.stdout + result.stderr


@pytest.mark.parametrize("unit_state", UNIT_STATES)
@pytest.mark.parametrize("exclude_dirs", UNSAFE_EXCLUSIONS)
def test_unsafe_exclusions_fail_before_any_write(
    tmp_path: Path, exclude_dirs: object, unit_state: str
) -> None:
    """Protect the validation gate against values systemd would misread.

    Each value would split an argument, expand a specifier or variable, be read
    as a flag, or name no basename. It must fail the role under its stable
    category before the first host write and before the service manager is
    touched, whatever unit state the fixture declares.
    """
    run = _run(
        tmp_path,
        exclude_dirs,
        _RunOptions(manage=True, unit_state=unit_state),
    )
    output = _output(run.result)

    assert run.result.returncode != 0, output
    assert FAILURE_CATEGORY in output, (
        f"{exclude_dirs!r} must report the stable failure category"
    )
    assert FIRST_WRITE_TASK not in output, (
        f"{exclude_dirs!r} must fail before the first task that writes to the host"
    )
    assert not run.calls, f"{exclude_dirs!r} must not reach systemd; saw {run.calls!r}"
    assert read_engine_violations(tmp_path) == [], (
        "a refused run must issue no engine command"
    )
    assert run.fixture.unit_bytes == run.unit_bytes, (
        "a refused run must leave fixture units alone"
    )
    assert run.fixture.sudoers.read_bytes() == run.sudoers_bytes, (
        "a refused run must leave the fixture policy bytes unchanged"
    )


@pytest.mark.parametrize("unit_state", UNIT_STATES)
@pytest.mark.parametrize(
    "exclude_dirs", ["target", None, 7], ids=["string", "null", "number"]
)
def test_released_engine_ignores_the_exclusions(
    tmp_path: Path, exclude_dirs: object, unit_state: str
) -> None:
    """Protect the opt-out path from the exclusion policy.

    With engine management disabled the role must neither validate the list nor
    format it in the decision record, so an invalid value cannot fail a host
    that hands the service to another supervisor. The outcome follows only the
    fixture's declared unit state: an absent unit is left alone, a present unit
    is stopped and disabled.
    """
    run = _run(
        tmp_path,
        exclude_dirs,
        _RunOptions(manage=False, unit_state=unit_state, verbose=True),
    )
    output = _output(run.result)

    assert run.result.returncode == 0, output
    assert FAILURE_CATEGORY not in output, (
        "a released engine must not validate the exclusions"
    )
    outcome = "stopped-and-disabled" if unit_state == "present" else "unchanged"
    assert re.search(
        r"codegraph engine: .*?\bmanaged=false\b.*?"
        rf"\bexclude_dirs=unmanaged\b.*?\baction=hand-off\b.*?\boutcome={outcome}\b",
        output,
    ), f"a released engine must report the fixture-driven record; got {output!r}"
    assert read_engine_violations(tmp_path) == [], (
        "a released engine must issue no unmodelled command"
    )
    assert not run.fixture.sudoers.exists(), "hand-off must remove the fixture policy"
    if unit_state == "absent":
        assert not run.calls, (
            f"an absent unit must not touch systemd; saw {run.calls!r}"
        )
        assert read_engine_state(tmp_path) == {}, (
            "an absent unit must leave no fake manager state"
        )
        assert not run.fixture.engine_unit.exists(), (
            "an absent engine unit must stay absent"
        )
        assert not run.fixture.liveness_timer.exists(), (
            "an absent liveness timer must stay absent"
        )
    else:
        assert run.calls == HANDOFF_CALLS, f"unexpected hand-off calls: {run.calls!r}"
        assert read_engine_state(tmp_path) == RETIRED_STATE, (
            "a present unit must be persisted as stopped and disabled"
        )
        assert run.fixture.unit_bytes == run.unit_bytes, (
            "hand-off must leave the unit files"
        )


def test_check_mode_keeps_the_fixture_state(tmp_path: Path) -> None:
    """A dry run must neither stop the fixture unit nor change fake state.

    Check mode still reads the fixture unit file, which is what makes the
    hand-off branch reachable, but every lifecycle task is skipped.
    """
    fixture = _fixture(tmp_path, "present")
    before = fixture.unit_bytes
    sudoers_before = fixture.sudoers.read_bytes()
    config = _config(
        tmp_path,
        fixture,
        "target",
        _RunOptions(manage=False, unit_state="present", verbose=True, check_mode=True),
    )

    result, calls = _execute(config)
    output = _output(result)

    assert result.returncode == 0, output
    assert calls == [], f"check mode must not touch systemd; saw {calls!r}"
    assert read_engine_violations(tmp_path) == [], (
        "check mode must issue no unmodelled command"
    )
    assert read_engine_state(tmp_path) == {}, (
        "check mode must not write fake manager state"
    )
    assert fixture.unit_bytes == before, "check mode must keep both unit files"
    assert fixture.sudoers.read_bytes() == sudoers_before, (
        "check mode must keep the fixture policy bytes"
    )
    assert re.search(
        r"codegraph engine: .*?\bcheck_mode=true\b.*?\boutcome=skipped\b", output
    ), f"the record must report the skipped hand-off; got {output!r}"


def test_second_handoff_run_is_quiet(tmp_path: Path) -> None:
    """A second converge must not repeat the stop, disable or missing-unit work.

    The engine task still asks for a daemon reload on every run, but the fake
    model persisted the first run's transitions, so the second run finds an
    inactive and disabled unit and only observes it.
    """
    fixture = _fixture(tmp_path, "present")
    before = fixture.unit_bytes
    first_config = _config(
        tmp_path,
        fixture,
        "target",
        _RunOptions(manage=False, unit_state="present"),
    )
    first_result, first_calls = _execute(first_config)
    assert first_result.returncode == 0, _output(first_result)
    assert ["disable", ENGINE_UNIT] in first_calls, (
        f"the first converge must disable the engine; saw {first_calls!r}"
    )
    retired = read_engine_state(tmp_path)
    assert retired == RETIRED_STATE, "the first converge must persist retirement"
    offset = len(read_logged_argv(tmp_path / CALL_LOG))

    second_config = _config(
        tmp_path,
        fixture,
        "target",
        _RunOptions(manage=False, unit_state="present", preserve_state=True),
    )
    second_result, second_calls = _execute(second_config, skip_calls=offset)

    assert second_result.returncode == 0, _output(second_result)
    assert second_calls == SECOND_CONVERGE_CALLS, (
        f"the second converge must only observe the retired units; {second_calls!r}"
    )
    assert read_engine_state(tmp_path) == retired, (
        "the second converge must not rewrite the persisted state"
    )
    assert fixture.unit_bytes == before, "both converges must leave the unit files"


def test_released_engine_honours_configured_initial_state(tmp_path: Path) -> None:
    """Fully retired configured units are observed, not transitioned again."""
    fixture = _fixture(tmp_path, "present")
    before = fixture.unit_bytes
    retired: dict[str, dict[str, object]] = {
        ENGINE_UNIT: {"runtime": "inactive", "enabled": False},
        ENGINE_LIVENESS_TIMER: {"runtime": "inactive", "enabled": False},
    }
    config = _config(
        tmp_path,
        fixture,
        "target",
        _RunOptions(
            manage=False,
            unit_state="present",
            verbose=True,
            initial_states=retired,
        ),
    )

    result, calls = _execute(config)
    output = _output(result)

    assert result.returncode == 0, output
    assert calls == SECOND_CONVERGE_CALLS, (
        f"a retired configured state must only be observed; got {calls!r}"
    )
    assert read_engine_state(tmp_path) == {}, (
        "observations must not persist the configured defaults"
    )
    assert re.search(
        r"codegraph engine: .*?\baction=hand-off\b.*?\boutcome=unchanged\b",
        output,
    ), f"the record must report an unchanged hand-off; got {output!r}"
    assert fixture.unit_bytes == before, "the unit files must be left alone"
