"""What a guildmaster role test says about a run that failed."""

from __future__ import annotations

from guildmaster_runner_events import RunnerEvent, failure_report, run_report
from role_harness import FailedRoleResult, RoleFailure, RoleFailureKind


def _failed(task: str, **result: str) -> RunnerEvent:
    """Build a failed-task event."""
    return {"event": "runner_on_failed", "event_data": {"task": task, "res": result}}


def test_the_report_keeps_the_failure_a_rescue_replaced() -> None:
    """The first failure is the cause, and a crash states it outside ``msg``."""
    events = [
        _failed("Wait", msg="MODULE FAILURE", module_stderr="ProcessLookupError"),
        _failed("Fail with the module's query error", msg="guildmaster_info failed"),
    ]

    report = failure_report(events)

    assert report.splitlines() == [
        "Wait: MODULE FAILURE | ProcessLookupError",
        "Fail with the module's query error: guildmaster_info failed",
    ], report


def test_a_run_with_no_failed_task_says_so() -> None:
    """A rejection that wrongly succeeds still gets a readable message."""
    report = failure_report([{"event": "runner_on_ok"}])

    assert report == "no task failed", report


def test_a_failed_run_with_no_failed_task_keeps_the_results_reasons() -> None:
    """An execution error fails no task, so only the result can say why."""
    reason = RoleFailure(RoleFailureKind.EXECUTION, "the run did not complete")
    result = FailedRoleResult(
        changed_count=0,
        ok_count=0,
        failed_count=0,
        argument_errors=(),
        failure_reasons=(reason,),
    )

    report = run_report(result, [])

    assert reason.message in report, report
    assert report.endswith("\nno task failed"), report
