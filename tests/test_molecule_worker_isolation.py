"""Regression tests for scheduler-owned Molecule worker identities.

The bounded scheduler derives one suffix per scenario, but a command-line
``MOLECULE_INSTANCE_SUFFIX`` on an outer invocation reaches the child Make
through ``MAKEFLAGS`` and, before the repair, replaced that derived suffix.
Two concurrent workers then shared a platform name, a fact cache and an
ephemeral directory.

These tests drive the production ``molecule`` target, the real scheduler and
GNU Make. Only Molecule is replaced, by a recorder that captures the identities
each worker was actually given. The expected identities come from the
production :func:`molecule_scenario_policy.scenario_suffix`, not from a rule
restated here.
"""

from __future__ import annotations

import shutil
import sys

import pytest
from molecule_worker_isolation_fixture import (
    MODE_COMMAND_LINE,
    MODE_ENVIRONMENT,
    MODE_MAKEFLAGS,
    SCENARIOS,
    SCRIPTS_DIRECTORY,
    Invocation,
    build_fixture,
)
from molecule_worker_isolation_runner import (
    RunOutcome,
    RunRequest,
    run_molecule,
)

if str(SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIRECTORY))

from molecule_scenario_policy import (
    MAX_SUFFIX_LENGTH,
    scenario_suffix,
)

GNU_MAKE_REQUIRED = pytest.mark.skipif(
    shutil.which("make") is None,
    reason="the reproduction drives the production Makefile through GNU Make",
)
EXPLICIT_MODES = (MODE_ENVIRONMENT, MODE_COMMAND_LINE, MODE_MAKEFLAGS)
MAXIMUM_SUFFIX = "a" * MAX_SUFFIX_LENGTH
FAILURE_EXIT_CODE = 7


def _records_with(outcome: RunOutcome, action: str) -> list[Invocation]:
    """Return the invocations for *action*, ``test`` or ``destroy``."""
    return [record for record in outcome.records if record.action == action]


def _suffixes(outcome: RunOutcome) -> dict[str, str]:
    """Return the suffix each scenario's test invocation inherited."""
    return {record.scenario: record.suffix for record in _records_with(outcome, "test")}


def _expected_suffixes(run_suffix: str) -> dict[str, str]:
    """Return the production-derived suffix for each scheduled scenario."""
    return {
        scenario: scenario_suffix(run_suffix, ordinal)
        for ordinal, scenario in enumerate(SCENARIOS)
    }


def _assert_workers_are_isolated(outcome: RunOutcome, run_suffix: str) -> None:
    """Assert two overlapping workers modelled distinct identities."""
    assert outcome.returncode == 0, outcome.output
    workers = _records_with(outcome, "test")
    assert len(workers) == len(SCENARIOS), (
        f"every scheduled scenario must run once: {outcome.records!r}"
    )
    assert all(record.barrier_passed for record in workers), (
        f"the two workers must overlap rather than serialise: {outcome.output}"
    )
    assert len({record.suffix for record in workers}) == len(SCENARIOS), (
        f"concurrent workers must not share a suffix: {workers!r}"
    )
    assert len({record.platform for record in workers}) == len(SCENARIOS), (
        f"concurrent workers must not share a platform name: {workers!r}"
    )
    assert len({record.fact_cache for record in workers}) == len(SCENARIOS), (
        f"concurrent workers must not share a fact cache: {workers!r}"
    )
    assert len({record.ephemeral_directory for record in workers}) == len(SCENARIOS), (
        f"concurrent workers must not share an ephemeral directory: {workers!r}"
    )
    assert all(record.ownership_marker == "1" for record in workers), (
        f"the scheduler must own every worker's cleanup: {workers!r}"
    )
    assert all(len(record.suffix) <= MAX_SUFFIX_LENGTH for record in workers), (
        f"every derived suffix must stay bounded: {workers!r}"
    )
    assert _suffixes(outcome) == _expected_suffixes(run_suffix), (
        "each worker must receive the production-derived suffix for its scenario"
    )


@GNU_MAKE_REQUIRED
def test_generated_suffixes_keep_concurrent_workers_apart(tmp_path) -> None:
    """The Makefile's generated identity must still be derived per worker."""
    tree = build_fixture(tmp_path)
    outcome = run_molecule(RunRequest(tree=tree))

    _assert_workers_are_isolated(outcome, tree.run_suffix())


@pytest.mark.parametrize("mode", EXPLICIT_MODES)
@GNU_MAKE_REQUIRED
def test_explicit_suffixes_are_derived_per_worker(tmp_path, mode: str) -> None:
    """Every supported explicit input must reach the worker through derivation."""
    tree = build_fixture(tmp_path)
    run_suffix = f"{mode}-worker-run"

    outcome = run_molecule(RunRequest(tree=tree, mode=mode, suffix=run_suffix))

    _assert_workers_are_isolated(outcome, run_suffix)


@pytest.mark.parametrize("mode", EXPLICIT_MODES)
@GNU_MAKE_REQUIRED
def test_maximum_length_suffixes_stay_bounded(tmp_path, mode: str) -> None:
    """A 40-character run identity must still produce distinct, bounded suffixes."""
    tree = build_fixture(tmp_path)
    expected = _expected_suffixes(MAXIMUM_SUFFIX)

    outcome = run_molecule(RunRequest(tree=tree, mode=mode, suffix=MAXIMUM_SUFFIX))

    assert len(set(expected.values())) == len(SCENARIOS), (
        "the production derivation must keep a maximum-length identity distinct"
    )
    assert all(len(suffix) <= MAX_SUFFIX_LENGTH for suffix in expected.values()), (
        f"the production derivation must stay bounded: {expected}"
    )
    _assert_workers_are_isolated(outcome, MAXIMUM_SUFFIX)


@pytest.mark.parametrize("mode", EXPLICIT_MODES)
@GNU_MAKE_REQUIRED
def test_empty_suffix_uses_the_run_fallback_identity(tmp_path, mode: str) -> None:
    """An empty explicit suffix must derive the documented fallback identities."""
    tree = build_fixture(tmp_path)

    outcome = run_molecule(RunRequest(tree=tree, mode=mode, suffix=""))

    _assert_workers_are_isolated(outcome, "")


@GNU_MAKE_REQUIRED
def test_failed_scenarios_clean_up_their_own_identity(tmp_path) -> None:
    """A failing worker must fail the run and clean up its own identity."""
    tree = build_fixture(tmp_path)
    run_suffix = "failure-worker-run"

    outcome = run_molecule(
        RunRequest(
            tree=tree,
            mode=MODE_COMMAND_LINE,
            suffix=run_suffix,
            exit_code=FAILURE_EXIT_CODE,
        )
    )

    # GNU Make reports status 2 for any failed recipe, so the scheduler's own
    # view of the failure is visible through the retained telemetry instead.
    assert outcome.returncode != 0, outcome.output
    failed_run = '"event": "finish", "operation": "scheduler.run", "outcome": "failure"'
    assert failed_run in outcome.output, outcome.output
    workers = _records_with(outcome, "test")
    cleanups = _records_with(outcome, "destroy")
    expected = _expected_suffixes(run_suffix)
    assert {record.scenario for record in workers} == set(SCENARIOS), (
        f"both admitted workers must be recorded: {workers!r}"
    )
    assert {record.scenario for record in cleanups} == set(SCENARIOS), (
        f"both failed workers must be cleaned up: {cleanups!r}"
    )
    for record in (*workers, *cleanups):
        assert record.suffix == expected[record.scenario], (
            f"{record.scenario} must keep its derived identity: {record!r}"
        )
        assert record.ownership_marker == "1", (
            f"cleanup of {record.scenario} must stay scheduler-owned: {record!r}"
        )
    for cleanup in cleanups:
        worker = next(
            record for record in workers if record.scenario == cleanup.scenario
        )
        assert cleanup.argv[:1] == ("destroy",), (
            f"cleanup must run the destroy command: {cleanup.argv!r}"
        )
        assert cleanup.ephemeral_directory == worker.ephemeral_directory, (
            f"cleanup must address the state its worker created: {cleanup!r}"
        )


@GNU_MAKE_REQUIRED
def test_a_command_line_state_override_is_refused_before_workers_start(
    tmp_path,
) -> None:
    """A command-line state directory would defeat the scheduler's isolation."""
    tree = build_fixture(tmp_path)

    outcome = run_molecule(
        RunRequest(
            tree=tree,
            extra_assignments=("MOLECULE_EPHEMERAL_DIRECTORY=/tmp/foreign-state",),
        )
    )

    assert outcome.returncode != 0, outcome.output
    assert "owned by the Molecule scheduler" in outcome.output, outcome.output
    assert not outcome.records, "no worker may start after the refusal"
    telemetry = tree.log_directory / "scheduler-telemetry.jsonl"
    assert not telemetry.exists(), "the scheduler must not start after the refusal"


@GNU_MAKE_REQUIRED
def test_conflicting_ownership_and_unrelated_overrides_are_preserved(
    tmp_path,
) -> None:
    """Scheduler ownership must win while unrelated overrides still propagate."""
    tree = build_fixture(tmp_path)
    run_suffix = "override-worker-run"

    outcome = run_molecule(
        RunRequest(
            tree=tree,
            mode=MODE_COMMAND_LINE,
            suffix=run_suffix,
            extra_assignments=(
                "MOLECULE_SCHEDULER_OWNS_CLEANUP=0",
                "WORKER_ISOLATION_MARKER=kept",
            ),
        )
    )

    assert outcome.returncode == 0, outcome.output
    assert outcome.records, "the run must record at least one invocation"
    for record in outcome.records:
        assert record.ownership_marker == "1", (
            f"a top-level ownership marker must not displace the scheduler's: {record!r}"
        )
        assert record.marker == "kept", (
            f"an unrelated command-line override must survive: {record!r}"
        )
    assert _suffixes(outcome) == _expected_suffixes(run_suffix), (
        "the ownership override must not disturb the derived identities"
    )
