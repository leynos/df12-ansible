"""Specify the role harness's infrastructure-free result contract.

The tests construct complete runner-shaped inputs only at the private parser
boundary, then assert that callers receive typed domain outcomes instead of
return codes, status labels or raw events. They also protect the construction
invariants that make successful and failed results unambiguous.
"""

import collections.abc as cabc
import dataclasses
import pathlib
import typing as typ

import pytest
from role_harness import (
    FailedRoleResult,
    RoleFailure,
    RoleFailureKind,
    RoleHarness,
    RoleHarnessConfig,
    RoleResult,
    SuccessfulRoleResult,
)
from role_harness.runner_doubles import QuietStreams
from role_harness.runner_support import _parse_role_result, _RunnerLike


@dataclasses.dataclass(slots=True)
class CompletedRunner(QuietStreams):
    """Represent a completed runner-shaped input for parser contract tests.

    Parameters
    ----------
    rc
        Return value supplied to the adapter's private failure classifier.
    status
        Completion label supplied to the adapter's private failure classifier.
    failed_count
        Failed-task count included in the complete statistics mapping.
    changed_count
        Changed-task count included in the complete statistics mapping.

    Notes
    -----
    ``stats`` and ``events`` give only the complete shape the adapter needs, and
    the test verifies that no runner-shaped data escapes into the result.
    """

    rc: int
    status: str
    failed_count: int
    changed_count: int = 1
    stats: object = dataclasses.field(init=False)
    events: cabc.Iterable[object] = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        """Populate the complete private runner inputs consumed by the adapter."""
        self.stats = {
            "changed": {"localhost": self.changed_count},
            "ok": {"localhost": 2},
            "failures": {"localhost": self.failed_count},
        }
        self.events = ({"event": "playbook_on_stats"},)


_EXECUTION_FAILURE_REASONS = (
    RoleFailure(
        RoleFailureKind.EXECUTION,
        "role execution did not complete successfully",
    ),
)
_TASK_FAILURE_REASONS = (
    RoleFailure(
        RoleFailureKind.TASK_FAILURES,
        "role execution reported failed tasks",
    ),
)


def _failed_result(
    failed_count: int = 0,
    reasons: tuple[RoleFailure, ...] = _EXECUTION_FAILURE_REASONS,
) -> FailedRoleResult:
    """Return a failed result reporting the given failed count and reasons."""
    return FailedRoleResult(
        changed_count=1,
        ok_count=2,
        failed_count=failed_count,
        argument_errors=(),
        failure_reasons=reasons,
    )


def _build_successful(counts: dict[str, int]) -> SuccessfulRoleResult:
    """Build a successful result from a task-count mapping."""
    return SuccessfulRoleResult(**counts, argument_errors=())


def _build_failed(counts: dict[str, typ.Any]) -> FailedRoleResult:
    """Build a failed result from a task-count mapping."""
    return FailedRoleResult(
        **counts,
        argument_errors=(),
        failure_reasons=_EXECUTION_FAILURE_REASONS,
    )


def test_role_result_rejects_an_ambiguous_domain_outcome() -> None:
    """Verify the base result cannot represent an ambiguous outcome.

    Notes
    -----
    The test asserts that Python's abstract base class mechanism requires a
    successful or failed variant.
    """
    with pytest.raises(TypeError, match="abstract class RoleResult"):
        RoleResult(
            changed_count=0,
            ok_count=0,
            failed_count=0,
            argument_errors=(),
        )


def test_failed_role_result_requires_a_failure_reason() -> None:
    """Verify failed results always include a domain-level diagnostic.

    Notes
    -----
    The test asserts the ``ValueError`` produced by an empty
    ``failure_reasons`` tuple.
    """
    with pytest.raises(ValueError, match="requires at least one"):
        FailedRoleResult(
            changed_count=0,
            ok_count=0,
            failed_count=0,
            argument_errors=(),
            failure_reasons=(),
        )


@pytest.mark.parametrize(
    ("runner", "expected_result"),
    [
        pytest.param(
            CompletedRunner(rc=0, status="successful", failed_count=0),
            SuccessfulRoleResult(
                changed_count=1,
                ok_count=2,
                failed_count=0,
                argument_errors=(),
            ),
            id="successful-execution",
        ),
        pytest.param(
            CompletedRunner(rc=2, status="successful", failed_count=0),
            _failed_result(),
            id="nonzero-execution",
        ),
        pytest.param(
            CompletedRunner(rc=0, status="failed", failed_count=0),
            _failed_result(),
            id="failed-execution-status",
        ),
        pytest.param(
            CompletedRunner(rc=0, status="successful", failed_count=1),
            _failed_result(1, _TASK_FAILURE_REASONS),
            id="failed-task",
        ),
        pytest.param(
            CompletedRunner(rc=2, status="failed", failed_count=1),
            _failed_result(1, _EXECUTION_FAILURE_REASONS + _TASK_FAILURE_REASONS),
            id="failed-execution-and-task",
        ),
    ],
)
def test_harness_maps_completed_runner_outcomes_to_domain_results(
    runner: CompletedRunner,
    expected_result: RoleResult,
) -> None:
    """Verify completed runner inputs map to the exact typed domain contract.

    Parameters
    ----------
    runner
        Complete runner-shaped input consumed by the private parser boundary.
    expected_result
        Infrastructure-free result expected from the public domain contract.
    """
    result = _parse_role_result(typ.cast("_RunnerLike", runner))

    assert result == expected_result, "Assertion condition failed"


def test_successful_role_result_rejects_failed_tasks() -> None:
    """Verify successful results cannot contradict their failed-task count.

    Notes
    -----
    The test asserts the ``ValueError`` produced by a contradictory count.
    """
    with pytest.raises(ValueError, match="cannot include failed tasks"):
        SuccessfulRoleResult(
            changed_count=0,
            ok_count=0,
            failed_count=1,
            argument_errors=(),
        )


@pytest.mark.parametrize(
    ("failed_count", "failure_reasons", "message"),
    [
        pytest.param(
            1,
            (RoleFailure(RoleFailureKind.EXECUTION, "role execution failed"),),
            "requires TASK_FAILURES",
            id="failed-tasks-without-task-failures-reason",
        ),
        pytest.param(
            0,
            (RoleFailure(RoleFailureKind.TASK_FAILURES, "role task failed"),),
            "cannot include TASK_FAILURES",
            id="task-failures-reason-without-failed-tasks",
        ),
    ],
)
def test_failed_role_result_requires_consistent_task_failure_reason(
    failed_count: int,
    failure_reasons: tuple[RoleFailure, ...],
    message: str,
) -> None:
    """Verify failed-task counts and reasons remain bidirectionally consistent.

    Parameters
    ----------
    failed_count
        Failed-task count used to construct the domain result.
    failure_reasons
        Non-empty reasons that deliberately contradict the failed-task count.
    message
        Expected fragment from the rejected construction diagnostic.

    Notes
    -----
    The public result contract must never report failed tasks without a stable
    task-failure reason, or report that reason when no task failed.
    """
    with pytest.raises(ValueError, match=message):
        FailedRoleResult(
            changed_count=0,
            ok_count=0,
            failed_count=failed_count,
            argument_errors=(),
            failure_reasons=failure_reasons,
        )


@pytest.mark.parametrize(
    ("builder", "counts"),
    [
        pytest.param(
            _build_successful,
            {"changed_count": -1, "ok_count": 0, "failed_count": 0},
            id="successful-negative-changed-count",
        ),
        pytest.param(
            _build_failed,
            {"changed_count": -1, "ok_count": 0, "failed_count": 0},
            id="failed-negative-changed-count",
        ),
        pytest.param(
            _build_successful,
            {"changed_count": 0, "ok_count": -1, "failed_count": 0},
            id="successful-negative-ok-count",
        ),
        pytest.param(
            _build_failed,
            {"changed_count": 0, "ok_count": -1, "failed_count": 0},
            id="failed-negative-ok-count",
        ),
        pytest.param(
            _build_successful,
            {"changed_count": 0, "ok_count": 0, "failed_count": -1},
            id="successful-negative-failed-count",
        ),
        pytest.param(
            _build_failed,
            {"changed_count": 0, "ok_count": 0, "failed_count": -1},
            id="failed-negative-failed-count",
        ),
    ],
)
def test_role_result_rejects_negative_task_counts(
    builder: cabc.Callable[[dict[str, int]], RoleResult],
    counts: dict[str, int],
) -> None:
    """Verify all concrete results reject impossible negative task counts.

    Parameters
    ----------
    builder
        Concrete result construction used to exercise inherited count
        validation.
    counts
        Task-count mapping containing one invalid negative value.

    Notes
    -----
    Each concrete result must call the common validator so a task-count
    invariant cannot differ by domain outcome.
    """
    with pytest.raises(ValueError, match="counts cannot be negative"):
        builder(counts)


def test_harness_reports_idempotence_violations_as_domain_results(
    tmp_path: pathlib.Path,
) -> None:
    """Verify idempotence reports the changed second domain result.

    Parameters
    ----------
    tmp_path
        Temporary directory for the harness's isolated runner state.

    Notes
    -----
    The test asserts the ``AssertionError`` raised when the second otherwise
    successful execution reports a change.
    """
    runner_results = iter((
        CompletedRunner(
            rc=0,
            status="successful",
            failed_count=0,
            changed_count=0,
        ),
        CompletedRunner(
            rc=0,
            status="successful",
            failed_count=0,
            changed_count=1,
        ),
    ))
    harness = RoleHarness(
        tmp_path,
        "dev_env_rocky_tests.role_harness.example_marker",
        config=RoleHarnessConfig(runner_run=lambda **_: next(runner_results)),
    )

    with pytest.raises(AssertionError) as exc_info:
        harness.idempotence({"example_marker_path": str(tmp_path / "marker")})

    result = exc_info.value.args[0]
    assert isinstance(result, SuccessfulRoleResult), (
        "idempotence violations must report the second domain result"
    )
    assert result.changed_count == 1, (
        "idempotence violations must retain the second run's changed count"
    )


_SUCCESSFUL_RESULT = SuccessfulRoleResult(
    changed_count=1, ok_count=2, failed_count=0, argument_errors=()
)


@pytest.mark.parametrize(
    ("result", "expected_successful", "expected_failures"),
    [
        pytest.param(_SUCCESSFUL_RESULT, True, False, id="successful-zero-failures"),
        pytest.param(_failed_result(), False, True, id="failed-with-reason"),
    ],
)
def test_domain_result_contract(
    result: RoleResult, expected_successful: bool, expected_failures: bool
) -> None:
    """Verify concrete results report their outcome and hide runner members.

    Parameters
    ----------
    result
        Concrete domain result under test.
    expected_successful
        Expected value of ``is_successful()`` for this outcome.
    expected_failures
        Expected value of ``has_failures()`` for this outcome.

    Notes
    -----
    ``rc``, ``status``, ``events`` and ``is_harness_error`` were public on
    ``origin/main`` before encapsulation.
    """
    assert result.is_successful() is expected_successful, "Assertion condition failed"
    assert result.has_failures() is expected_failures, "Assertion condition failed"
    for member in ("rc", "status", "events", "is_harness_error"):
        for target in (result, RoleResult, SuccessfulRoleResult, FailedRoleResult):
            assert not hasattr(target, member), f"{target!r} exposes {member}"
