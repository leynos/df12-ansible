"""Regression tests for the role harness incomplete-statistics contract.

``runner_support._parse_role_result`` treats a runner result as complete only
when the ``changed``, ``ok`` and ``failures`` buckets are mapping-shaped and a
``playbook_on_stats`` event is present. These tests pin that gate, because an
incomplete result also reports zero counts and would otherwise be
indistinguishable from a genuine no-change run.
"""

import collections.abc as cabc
import dataclasses
import typing as typ

import pytest
from role_harness import FailedRoleResult, RoleFailureKind, RoleResult
from role_harness.runner_support import _parse_role_result, _RunnerLike


@dataclasses.dataclass(slots=True)
class _SuccessfulOutcomeRunner:
    """Runner double reporting a zero return value and success status."""

    stats: object
    events: cabc.Iterable[object]
    rc: int = 0
    status: str = "successful"


def _parse_successful_outcome(
    *, stats: object, events: cabc.Iterable[object]
) -> RoleResult:
    """Parse a successful-process runner double with the given payload."""
    return _parse_role_result(
        typ.cast(
            "_RunnerLike",
            _SuccessfulOutcomeRunner(stats=stats, events=events),
        )
    )


@pytest.mark.parametrize(
    "stats",
    [
        pytest.param(None, id="none-stats"),
        pytest.param("not a mapping", id="non-mapping-stats"),
        pytest.param({}, id="empty-stats"),
        pytest.param(
            {"ok": {"localhost": 2}, "failures": {"localhost": 0}},
            id="missing-changed",
        ),
        pytest.param(
            {"changed": {"localhost": 1}, "failures": {"localhost": 0}},
            id="missing-ok",
        ),
        pytest.param(
            {"changed": {"localhost": 1}, "ok": {"localhost": 2}},
            id="missing-failures",
        ),
        pytest.param(
            {
                "changed": "not a mapping",
                "ok": {"localhost": 2},
                "failures": {"localhost": 0},
            },
            id="non-mapping-changed",
        ),
        pytest.param(
            {
                "changed": {"localhost": 1},
                "ok": "not a mapping",
                "failures": {"localhost": 0},
            },
            id="non-mapping-ok",
        ),
        pytest.param(
            {
                "changed": {"localhost": 1},
                "ok": {"localhost": 2},
                "failures": "not a mapping",
            },
            id="non-mapping-failures",
        ),
    ],
)
def test_parse_treats_incomplete_stats_as_domain_failure(stats: object) -> None:
    """Verify every incomplete statistics shape becomes a domain failure.

    Parameters
    ----------
    stats
        Runner statistics shape that must not satisfy the completeness gate.

    Notes
    -----
    The parser requires mapping-shaped ``changed``, ``ok`` and ``failures``
    buckets, so an otherwise successful process outcome must not hide a missing
    or non-mapping bucket. Each incomplete shape yields a ``FailedRoleResult``
    with zeroed counts and exactly one ``INCOMPLETE_RESULT`` reason.
    """
    result = _parse_successful_outcome(
        stats=stats,
        events=({"event": "playbook_on_stats"},),
    )

    assert isinstance(result, FailedRoleResult), "Assertion condition failed"
    assert (result.changed_count, result.ok_count, result.failed_count) == (0, 0, 0), (
        "Assertion condition failed"
    )
    assert tuple(reason.kind for reason in result.failure_reasons) == (
        RoleFailureKind.INCOMPLETE_RESULT,
    ), "Assertion condition failed"


@pytest.mark.parametrize(
    "events",
    [
        pytest.param((), id="no-events"),
        pytest.param(({"event": "runner_on_ok"},), id="unrelated-event"),
        pytest.param((42,), id="non-mapping-event"),
    ],
)
def test_parse_requires_stats_event_for_complete_stats(
    events: tuple[object, ...],
) -> None:
    """Verify complete statistics still need the stats event.

    Parameters
    ----------
    events
        Runner events that lack a ``playbook_on_stats`` event.

    Notes
    -----
    Complete ``changed``, ``ok`` and ``failures`` buckets are necessary but not
    sufficient; without the stats event the parser cannot trust the counts, so
    the result must still be an ``INCOMPLETE_RESULT`` domain failure reporting
    zeroed counts for all three buckets.
    """
    result = _parse_successful_outcome(
        stats={
            "changed": {"localhost": 1},
            "ok": {"localhost": 2},
            "failures": {"localhost": 0},
        },
        events=events,
    )

    assert isinstance(result, FailedRoleResult), "Assertion condition failed"
    assert (result.changed_count, result.ok_count, result.failed_count) == (0, 0, 0), (
        "Assertion condition failed"
    )
    assert tuple(reason.kind for reason in result.failure_reasons) == (
        RoleFailureKind.INCOMPLETE_RESULT,
    ), "Assertion condition failed"
