"""Tests for one scenario process, from launch to teardown.

The scheduler reaches every process through the injected runtime, so these
paths are also the ones a handwritten invocation of the runner uses. The tests
pin what a run reports when a scenario cannot start, what the launch error
carries to the boundary that records it, that an unopenable log stays a storage
failure rather than becoming a scenario that would not start, and that a
teardown outliving its budget is abandoned instead of awaited.
"""

import collections.abc as cabc
import contextlib
import importlib
import re
import sys
import types
from pathlib import Path

import pytest
from molecule_scenario_policy import bounded_identifier

CLEANUP_TIMEOUT_SECONDS = 0.5


@pytest.fixture
def exit_stack() -> cabc.Iterator[contextlib.ExitStack]:
    """Close every runtime a test opens once the test ends."""
    with contextlib.ExitStack() as stack:
        yield stack


def _write_make_script(tmp_path: Path, name: str, script: str) -> Path:
    """Write an executable Python script that stands in for Make."""
    executable = tmp_path / name
    executable.write_text(f"#!{sys.executable}\n{script}", encoding="utf-8")
    executable.chmod(0o755)
    return executable


HUNG_MAKE_SCRIPT = """import time

time.sleep(300)
"""
EXITING_MAKE_SCRIPT = """import sys

sys.exit(0)
"""


def test_cleanup_scenario_abandons_a_hung_destroy_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scheduler_modules: tuple[types.ModuleType, types.ModuleType],
    exit_stack: contextlib.ExitStack,
) -> None:
    """Teardown that outlives its budget must be killed instead of awaited."""
    runner, processes = scheduler_modules
    adapters = importlib.import_module("molecule_scenario_adapters")
    events = importlib.import_module("molecule_scenario_events")
    policy = importlib.import_module("molecule_scenario_policy")
    monkeypatch.setattr(processes, "CLEANUP_TIMEOUT_SECONDS", CLEANUP_TIMEOUT_SECONDS)
    config = runner.RunnerConfig(
        jobs=1,
        run_suffix="test-run-123",
        make=str(_write_make_script(tmp_path, "hung-make", HUNG_MAKE_SCRIPT)),
        targets=("molecule-scenario-hung",),
    )
    runtime = exit_stack.enter_context(adapters.production_runtime(str(tmp_path)))
    log = runtime.logs.open_log(bounded_identifier("molecule-scenario-hung"))
    # The scenario itself has already finished, so the record needs a reaped
    # child rather than a live one. It is started through the same platform,
    # command, and environment adapters the scheduler uses, which keeps their
    # rendering of a scenario command on the tested path.
    placeholder = policy.ScenarioCommand(
        program=str(_write_make_script(tmp_path, "exiting-make", EXITING_MAKE_SCRIPT)),
        target="molecule-scenario-hung",
        suffix=policy.scenario_suffix(config.run_suffix, 0),
    )
    placeholder_process = runtime.processes.start(
        placeholder,
        runtime.environment.scenario_environment(placeholder),
        log.stream,
    )
    scenario = processes._ActiveScenario(
        target="molecule-scenario-hung",
        ordinal=0,
        process=placeholder_process,
        log=log,
        started_at=runtime.clock.monotonic(),
    )

    services = events._RunServices(config=config, runtime=runtime)
    returncode = processes._cleanup_scenario(services, scenario)
    log.close()

    assert placeholder_process.wait() == 0, (
        "the placeholder scenario process must be reaped"
    )
    assert returncode == processes.CLEANUP_TIMEOUT_RETURNCODE, (
        "an abandoned teardown must report a cleanup failure"
    )
    assert "was killed" in Path(log.path).read_text(encoding="utf-8"), (
        "the retained log must record the abandoned teardown"
    )


def test_unstartable_scenario_is_reported_by_the_public_runner(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    scheduler_modules: tuple[types.ModuleType, types.ModuleType],
    exit_stack: contextlib.ExitStack,
) -> None:
    """A scenario whose program cannot be executed fails the run as ``127``.

    The reason comes from the adapter's own :class:`OSError`, which makes a
    program that cannot be executed the only way to reach this path. The run
    reports the failure to the operator, retains a diagnostic log naming what
    could not be started, and passes the same detail to the summary the exit
    status is read from.
    """
    runner, _processes = scheduler_modules
    adapters = importlib.import_module("molecule_scenario_adapters")
    missing_make = tmp_path / "absent-make"
    target = "molecule-scenario-absent"
    config = runner.RunnerConfig(
        jobs=1,
        run_suffix="test-run-123",
        make=str(missing_make),
        targets=(target,),
    )
    runtime = exit_stack.enter_context(adapters.production_runtime(str(tmp_path)))

    status = runner.run_scenarios(config, runtime)

    assert status == 127, "an unstartable scenario must fail the run"
    report = capsys.readouterr().out
    assert f"FAIL   {target}  not started" in report, (
        f"the run must report the scenario it could not start, got:\n{report}"
    )
    log_path = tmp_path / f"{bounded_identifier(target)}.log"
    assert str(log_path) in report, "the report must name the retained log"
    diagnostic = log_path.read_text(encoding="utf-8")
    assert diagnostic.startswith(f"Unable to start {target}: "), (
        f"the retained log must open with the failure, got {diagnostic!r}"
    )
    assert str(missing_make) in diagnostic, (
        "the retained log must carry the adapter's own reason"
    )


def test_start_error_exposes_the_target_and_reason_as_attributes() -> None:
    """The launch error must carry its two details as data, not only as prose.

    The scheduler boundary records a start failure by reading these attributes
    instead of parsing the message, so both are part of the error's contract.
    """
    policy = importlib.import_module("molecule_scenario_policy")

    error = policy.ScenarioStartError("molecule-scenario-absent", "make vanished")

    assert error.target == "molecule-scenario-absent", (
        f"the error must name the scenario, got {error.target!r}"
    )
    assert error.reason == "make vanished", (
        f"the error must carry the reason, got {error.reason!r}"
    )
    assert error.reason in str(error), (
        "an uncaught launch failure must still read as prose"
    )


def test_unopenable_log_is_not_reported_as_a_scenario_that_would_not_start(
    tmp_path: Path,
    scheduler_modules: tuple[types.ModuleType, types.ModuleType],
    exit_stack: contextlib.ExitStack,
) -> None:
    """A storage failure must surface as its own error, not as a start failure.

    Opening the scenario's log precedes the launch, and its failure is a
    storage problem rather than a scenario that could not run. Translating it
    the same way would record the scenario as one that would not start, so the
    two are kept apart: the :class:`OSError` travels out of the scheduler
    boundary instead of being absorbed as that scenario's outcome.
    """
    runner, processes = scheduler_modules
    adapters = importlib.import_module("molecule_scenario_adapters")
    events = importlib.import_module("molecule_scenario_events")
    policy = importlib.import_module("molecule_scenario_policy")
    # A file where the log directory should be: opening a log beneath it raises
    # from the same Path.open a full or read-only log directory would.
    blocked = tmp_path / "log-directory"
    blocked.write_text("not a directory", encoding="utf-8")
    target = "molecule-scenario-shellcheck-rocky10"
    config = runner.RunnerConfig(
        jobs=1,
        run_suffix="test-run-123",
        make="make",
        targets=(target,),
    )
    services = events._RunServices(
        config=config,
        runtime=exit_stack.enter_context(adapters.production_runtime(str(blocked))),
    )

    with pytest.raises(
        OSError,
        match=re.escape(f"{bounded_identifier(target)}.log"),
    ) as raised:
        processes._start_scenario(services, target, 0)

    assert not isinstance(raised.value, policy.ScenarioStartError), (
        "a log that cannot be opened is a storage failure, not a scenario that "
        "would not start"
    )
