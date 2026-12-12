"""Contract tests for the harness argument-spec error classification.

An argument-spec failure reaches the harness parser as a runner event whose
message describes the rejected variable, so these tests pin the classification
of the message shapes the fixture role can produce, exercised through the same
runner doubles as the rest of the parser contract suite.
"""

import typing as typ

import pytest
from role_harness import ArgumentError, FailedRoleResult
from role_harness.runner_doubles import DegenerateRunner
from role_harness.runner_support import _parse_role_result, _RunnerLike

# Complete buckets, so parsing reaches completed-result classification.
_ARGUMENT_ERROR_STATS = {"changed": {}, "ok": {}, "failures": {"localhost": 1}}


@pytest.mark.parametrize(
    ("raw_error", "expected_error"),
    [
        pytest.param(
            "custom module validation failed",
            ArgumentError(
                variable="",
                kind="other",
                message="custom module validation failed",
            ),
            id="unmatched",
        ),
        pytest.param(
            "value of example_marker_mode must be one of: fast, slow",
            ArgumentError(
                variable="example_marker_mode",
                kind="choices",
                message="value of example_marker_mode must be one of: fast, slow",
            ),
            id="choices",
        ),
    ],
)
def test_harness_classifies_argument_errors(
    raw_error: str, expected_error: ArgumentError
) -> None:
    """Verify that harness classifies argument errors by their message shape."""
    runner = DegenerateRunner(
        rc=2,
        status="failed",
        stats=_ARGUMENT_ERROR_STATS,
        events=(
            {
                "event": "runner_on_failed",
                "event_data": {"res": {"argument_errors": [raw_error]}},
            },
            {"event": "playbook_on_stats"},
        ),
    )

    result = _parse_role_result(typ.cast("_RunnerLike", runner))

    assert isinstance(result, FailedRoleResult), (
        "argument-spec errors must produce a failed domain result"
    )
    assert result.argument_errors == (expected_error,), "Assertion condition failed"


def test_harness_ignores_malformed_argument_error_events() -> None:
    """Verify that harness ignores malformed argument error events."""
    runner = DegenerateRunner(
        rc=2,
        status="failed",
        stats=_ARGUMENT_ERROR_STATS,
        events=(
            "not an event mapping",
            {"event": "runner_on_failed", "event_data": "not a mapping"},
            {"event": "runner_on_failed", "event_data": {"res": "not a mapping"}},
            {
                "event": "runner_on_failed",
                "event_data": {"res": {"argument_errors": "not a list"}},
            },
            {
                "event": "runner_on_failed",
                "event_data": {"res": {"argument_errors": [42]}},
            },
            {"event": "playbook_on_stats"},
        ),
    )

    result = _parse_role_result(typ.cast("_RunnerLike", runner))

    assert not result.argument_errors, "Assertion condition failed"
