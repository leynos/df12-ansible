"""Cancellation and cleanup tests for the retained infrastructure targets.

The two retained infrastructure targets own a cleanup policy the plain
scenarios do not have: destroy on a successful or directly failed run, defer an
abnormal scheduler-owned cleanup, preserve a primary failure, and fail a
successful run whose destroy fails. These tests drive the real Makefile with
the fake tools in `infra_tools_cleanup_harness`.
"""

from __future__ import annotations

import json
import signal
import subprocess
from pathlib import Path

import infra_tools_cleanup_harness as harness_module
import pytest
from infra_tools_cleanup_harness import (
    DRIVER,
    INSTANCE_PREFIXES,
    ROLE_DIRECTORY,
    SCENARIOS,
    TARGET_NAMES,
    Harness,
    run_cancelled,
)


@pytest.mark.parametrize("target", TARGET_NAMES[:1], ids=str)
def test_a_workflow_that_never_reaches_its_stage_is_stopped(
    target: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A readiness failure must reap the child rather than hang on it."""
    # Bound the wait so the test exercises the failure path, not the deadline.
    monkeypatch.setattr(harness_module, "READY_TIMEOUT_SECONDS", 0.5, raising=True)
    harness = Harness(target, tmp_path)
    with pytest.raises(AssertionError, match="did not reach its interruptible stage"):
        harness_module.run_stalled(harness, "never")

    # No live Make child may survive the failed readiness check: the fake
    # Molecule would otherwise keep writing to the closed log pipe.
    survivors = subprocess.run(
        ["pgrep", "-f", str(harness.molecule)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert survivors.returncode != 0, (
        f"a readiness failure must leave no live child: {survivors.stdout!r}"
    )


@pytest.mark.parametrize("target", TARGET_NAMES, ids=str)
@pytest.mark.parametrize("stage", ["provisioning", "behaviour"])
@pytest.mark.parametrize("interrupt", [signal.SIGINT, signal.SIGTERM])
def test_cancellation_destroys_the_retained_instance_once(
    target: str,
    stage: str,
    interrupt: signal.Signals,
    tmp_path: Path,
) -> None:
    """Cancellation must defer to the scheduler's single destroy."""
    scenario = SCENARIOS[target]
    _, events = run_cancelled(Harness(target, tmp_path), stage, interrupt)
    assert events[0] == "bdd-smoke", (
        "the compatibility preflight must finish before a live scenario starts"
    )
    marker = f"test:{scenario}" if stage == "provisioning" else "behaviour"
    assert marker in events, f"the {stage} stage must begin before cancellation"
    after = events[events.index(marker) + 1 :]
    assert after.count(f"destroy:{scenario}") == 1, (
        "cancellation must destroy the retained instance exactly once"
    )


@pytest.mark.parametrize("target", TARGET_NAMES, ids=str)
def test_scheduler_owned_failure_defers_cleanup(target: str, tmp_path: Path) -> None:
    """A scheduler-owned abnormal exit must leave cleanup to the scheduler."""
    scenario = SCENARIOS[target]
    harness = Harness(target, tmp_path)
    result = harness.run(MOLECULE_SCHEDULER_OWNS_CLEANUP="1", FAKE_TEST_STATUS="2")
    assert result.returncode != 0, "a failed scenario must fail the target"
    events = harness.events()
    assert f"test:{scenario}" in events, "the scenario test must have started"
    assert events.count(f"destroy:{scenario}") == 1, (
        "a scheduler-owned failure must leave the only destroy to the prologue"
    )


@pytest.mark.parametrize("target", TARGET_NAMES, ids=str)
def test_success_path_destroy_failure_fails_the_target(
    target: str, tmp_path: Path
) -> None:
    """A destroy failure after a successful run must not pass silently."""
    scenario = SCENARIOS[target]
    harness = Harness(target, tmp_path)
    result = harness.run(FAKE_FAIL_DESTROY_AFTER_TEST="1")
    assert result.returncode != 0, (
        "a successful scenario whose destroy failed must fail the target"
    )
    assert "failed to destroy" in result.stderr, (
        f"the failure must name the destroy: {result.stderr!r}"
    )
    events = harness.events()
    assert events.count(f"destroy:{scenario}") == 2, (
        "the prologue and the trap must each attempt one destroy"
    )


@pytest.mark.parametrize("target", TARGET_NAMES, ids=str)
def test_successful_run_destroys_and_wires_the_experiment(
    target: str, tmp_path: Path
) -> None:
    """A successful run must destroy once and hand the instance to the suite."""
    scenario = SCENARIOS[target]
    prefix = INSTANCE_PREFIXES[scenario]
    harness = Harness(target, tmp_path)
    result = harness.run()
    assert result.returncode == 0, (
        f"the retained target failed: stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    events = harness.events()
    assert events == [
        f"destroy:{scenario}",
        f"test:{scenario}",
        "behaviour",
        f"destroy:{scenario}",
    ], f"the prologue, test, experiment and trap must run in order: {events}"

    snapshot = json.loads((tmp_path / "environment.json").read_text(encoding="utf-8"))
    suffix = snapshot["MOLECULE_INSTANCE_SUFFIX"]
    assert suffix, "the target must forward the generated instance suffix"
    assert snapshot["INFRA_TOOLS_MOLECULE_SCENARIO"] == scenario, (
        "the experiment must address the scenario the target ran"
    )
    assert snapshot["INFRA_TOOLS_MOLECULE_INSTANCE"] == f"{prefix}-{suffix}", (
        "the experiment must observe the suffixed instance the scenario retained"
    )
    assert snapshot["INFRA_TOOLS_MOLECULE_COMMAND"] == str(harness.molecule), (
        "the experiment must run the same Molecule command as the target"
    )
    assert snapshot["INFRA_TOOLS_ROLE_DIRECTORY"] == str(ROLE_DIRECTORY), (
        "the experiment must run from the role directory the target used"
    )
    assert snapshot["CONTAINER_DRIVER"] == DRIVER, (
        "the experiment must use the target's container driver"
    )
