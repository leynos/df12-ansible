"""Tests for the bounded Molecule scenario scheduler.

The tests run the scheduler with a fake ``make``, rendered from
``fixtures/fake_make.py.tmpl``. Each process it starts is a worker that records
its target in a shared state file instead of running a scenario, so that the
tests can read what was admitted, finished, signalled and cleaned up.
"""

import importlib
import json
import os
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

SCRIPTS_DIRECTORY = Path(__file__).resolve().parents[1]
RUNNER = SCRIPTS_DIRECTORY / "molecule_scenario_runner.py"
# Number of targets ``make molecule`` schedules. The Makefile is the source of
# truth, and ``tests/molecule_makefile_test_utils.py`` checks its scenario
# targets bidirectionally against the discovered scenarios, so a scenario added
# there without updating this count fails that contract first.
SCHEDULED_SCENARIO_COUNT = 19


@pytest.fixture(name="runner_module")
def runner_module_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> types.ModuleType:
    """Import the scheduler through the same module path used by tests."""
    monkeypatch.syspath_prepend(str(SCRIPTS_DIRECTORY))
    importlib.invalidate_caches()
    return importlib.import_module("molecule_scenario_runner")


@pytest.mark.parametrize(
    ("cpu_count", "expected"),
    [(1, 2), (8, 2), (9, 3), (23, 7), (24, 8), (30, 10), (32, 10), (100, 10)],
)
def test_default_worker_count_is_bounded_and_cpu_scaled(
    runner_module: types.ModuleType,
    cpu_count: int,
    expected: int,
) -> None:
    """The issue-specified CPU divisor and its bounds determine the default."""
    assert runner_module.default_worker_count(cpu_count) == expected, (
        f"cpu_count={cpu_count} must yield {expected} workers"
    )


def test_scenario_suffixes_are_safe_distinct_and_bounded(
    runner_module: types.ModuleType,
) -> None:
    """Worker suffixes should retain top-level identity within 40 characters."""
    long_run_suffix = "developer-very-long-branch-name-that-needs-truncation-12345"

    # One ordinal per scheduled target. ``range`` is pinned to the current
    # inventory so a new scenario is covered here too; the generated properties
    # in ``test_molecule_scenario_policy_properties`` cover arbitrary ordinals.
    suffixes = {
        runner_module.scenario_suffix(long_run_suffix, ordinal)
        for ordinal in range(SCHEDULED_SCENARIO_COUNT)
    }

    assert len(suffixes) == SCHEDULED_SCENARIO_COUNT, (
        "each ordinal must yield a distinct suffix"
    )
    assert all(len(suffix) <= 40 for suffix in suffixes), (
        "scenario suffixes must stay within the 40-character cap"
    )
    assert all(suffix.replace("-", "").isalnum() for suffix in suffixes), (
        "scenario suffixes must contain only safe name characters"
    )


# The fake Make the scheduler tests drive records every step in a locked,
# atomically replaced JSON file the test can poll while the scheduler runs. It
# lives in a template beside this module rather than as a literal in the writer
# below so the writer stays a writer and the program can be read on its own
# terms.
FAKE_MAKE_TEMPLATE = Path(__file__).resolve().parent / "fixtures" / "fake_make.py.tmpl"
# The interpreter a rendered fake Make runs under is the one running the tests,
# which differs per machine, so the tracked template names a placeholder there
# instead and the writer substitutes it.
_INTERPRETER_PLACEHOLDER = "`@PYTHON`@"


def _write_fake_make(tmp_path: Path) -> Path:
    """Render the fake Make template as an executable for this interpreter."""
    source = FAKE_MAKE_TEMPLATE.read_text(encoding="utf-8")
    executable = tmp_path / "fake-make"
    executable.write_text(
        source.replace(_INTERPRETER_PLACEHOLDER, sys.executable), encoding="utf-8"
    )
    executable.chmod(0o755)
    return executable


def test_fake_make_renders_the_interpreter_running_the_tests(tmp_path: Path) -> None:
    """The rendered fake Make must start with the running interpreter's shebang."""
    executable = _write_fake_make(tmp_path)

    assert executable.read_text(encoding="utf-8").startswith(f"#!{sys.executable}"), (
        "the rendered fake Make must run under the interpreter running the tests"
    )


def _initial_state(tmp_path: Path) -> Path:
    """Create the fake runner's initial state file."""
    state_path = tmp_path / "state.json"
    state_path.write_text(
        json.dumps({
            "active": 0,
            "maximum": 0,
            "started": [],
            "finished": [],
            "cleaned": [],
            "cleanup_suffixes": [],
            "cleanup_suffix_by_target": {},
            "signalled": [],
            "suffix_by_target": {},
            "suffixes": [],
        }),
        encoding="utf-8",
    )
    return state_path


def _runner_command(
    fake_make: Path,
    log_directory: Path,
    *targets: str,
    jobs: int = 2,
) -> list[str]:
    """Return a scheduler command for fake scenario targets."""
    return [
        sys.executable,
        str(RUNNER),
        "--jobs",
        str(jobs),
        "--run-suffix",
        "test-run-123",
        "--log-directory",
        str(log_directory),
        "--make",
        str(fake_make),
        *targets,
    ]


def test_scheduler_bounds_concurrency_and_separates_logs(tmp_path: Path) -> None:
    """A fake run should respect its ceiling and retain readable evidence."""
    fake_make = _write_fake_make(tmp_path)
    state_path = _initial_state(tmp_path)
    log_directory = tmp_path / "logs"
    # No worker finishes before two have started, so the two do overlap; the
    # delay then keeps workers alive long enough for a third to be seen.
    env = {
        **os.environ,
        "FAKE_STATE": str(state_path),
        "FAKE_RENDEZVOUS": "2",
        "FAKE_DELAY": "0.5",
    }
    targets = tuple(f"molecule-scenario-{number}" for number in range(5))

    result = subprocess.run(
        _runner_command(fake_make, log_directory, *targets, jobs=2),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    state = json.loads(state_path.read_text(encoding="utf-8"))

    assert result.returncode == 0, result.stderr
    assert state["maximum"] == 2, "the scheduler must cap concurrency at --jobs"
    assert state["active"] == 0, "every worker must finish before the scheduler returns"
    assert set(state["started"]) == set(targets), "every target must be admitted"
    assert len(set(state["suffixes"])) == len(targets), (
        "each worker must receive a distinct instance suffix"
    )
    assert "PASS" in result.stdout, "the summary must report passing scenarios"
    for target in targets:
        log_file = log_directory / f"{target}.log"
        assert target in log_file.read_text(encoding="utf-8"), (
            f"{target} must retain its own log"
        )


def test_scheduler_stops_admission_after_first_failure(tmp_path: Path) -> None:
    """A failure should preserve active cleanup and leave queued work unstarted."""
    fake_make = _write_fake_make(tmp_path)
    state_path = _initial_state(tmp_path)
    targets = tuple(f"molecule-scenario-{number}" for number in range(5))
    # The successful worker ends only once the failed one is being cleaned up.
    # The scheduler cleans up and records the failure before it looks for a
    # free slot again, so no load can let a third target in first.
    env = {
        **os.environ,
        "FAKE_STATE": str(state_path),
        "FAKE_DELAY": "0",
        "FAKE_FAIL_TARGET": targets[0],
        "FAKE_FAIL_DELAY": "0",
        "FAKE_WAIT_FOR_CLEANUP": "1",
    }

    result = subprocess.run(
        _runner_command(fake_make, tmp_path / "logs", *targets, jobs=2),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    state = json.loads(state_path.read_text(encoding="utf-8"))

    assert result.returncode == 7, "the first scenario failure code must propagate"
    assert set(state["started"]) == set(targets[:2]), (
        "admission must stop after the first failure"
    )
    assert sorted(state["finished"]) == sorted(targets[:2]), (
        "active workers must finish before the scheduler returns"
    )
    cleanup_target = targets[0].replace("scenario", "cleanup", 1)
    assert state["cleaned"] == [cleanup_target], (
        "the failed target must be cleaned up exactly once"
    )
    # Compare suffixes per target: child processes append to the shared lists
    # in lock-acquisition order, so list order is not admission order.
    created_suffix = state["suffix_by_target"][targets[0]]
    destroyed_suffix = state["cleanup_suffix_by_target"][cleanup_target]
    assert destroyed_suffix == created_suffix, (
        "cleanup must destroy the same instance the scenario created"
    )
    assert state["active"] == 0, "no worker may remain active"
    assert "FAIL" in result.stdout, "the summary must report the failure"
    assert "SKIP" in result.stdout, "queued work must be reported as skipped"
    for target in targets[2:]:
        log_file = tmp_path / "logs" / f"{target}.log"
        assert log_file.read_text(encoding="utf-8").startswith("SKIP:"), (
            f"{target} must record that admission stopped"
        )


def test_scheduler_signals_and_waits_for_active_workers(tmp_path: Path) -> None:
    """External termination should clean active workers before returning."""
    fake_make = _write_fake_make(tmp_path)
    state_path = _initial_state(tmp_path)
    targets = tuple(f"molecule-scenario-{number}" for number in range(4))
    # The workers outlast any wait below, so only the signal ends them.
    env = {**os.environ, "FAKE_STATE": str(state_path), "FAKE_DELAY": "300"}
    with subprocess.Popen(
        _runner_command(fake_make, tmp_path / "logs", *targets, jobs=2),
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            if state["active"] == 2:
                break
            time.sleep(0.02)
        else:
            process.kill()
            pytest.fail("fake workers did not start before the deadline")

        process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=60)
        state = json.loads(state_path.read_text(encoding="utf-8"))

        assert process.returncode == 143, stderr
        assert set(state["started"]) == set(targets[:2]), (
            "only the admitted targets may start"
        )
        assert sorted(state["signalled"]) == sorted(targets[:2]), (
            "every active worker must receive the forwarded signal"
        )
        assert set(state["cleaned"]) == {
            target.replace("scenario", "cleanup", 1) for target in targets[:2]
        }, "every interrupted worker must be cleaned up"
        assert sorted(state["cleanup_suffixes"]) == sorted(state["suffixes"][:2]), (
            "each interrupted worker must be destroyed under its own suffix"
        )
        assert state["active"] == 0, "no worker may remain active after cancellation"
        assert "CANCEL" in stdout, "the summary must report cancellation"
    for target in targets[2:]:
        log_file = tmp_path / "logs" / f"{target}.log"
        assert log_file.read_text(encoding="utf-8").startswith("CANCEL:"), (
            f"{target} must record that admission stopped"
        )
