"""What a guildmaster role test says about a run that failed.

When a guildmaster role test fails, it shows the text that
``guildmaster_runner_events`` builds from the events of the Ansible run. If that
text drops a failure or its cause, the test cannot be diagnosed from its output,
so the text is tested here without running a role.

``failure_report`` must give every failed task one entry of its own, rescued
failures included, with its message and any module crash output, and must label
a task that has no name or no message. ``run_report`` must put the role result
before that report, because a run can fail without a failed task.

The events here are written by hand or generated. ``role_harness``, which runs
the real roles elsewhere, supplies only the shape of a failed role result.
"""

from __future__ import annotations

import typing as typ

from guildmaster_runner_events import (
    RunnerEvent,
    event_result,
    failure_report,
    run_report,
)
from hypothesis import example, given
from hypothesis import strategies as st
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


_FAILURES = ("runner_on_failed", "runner_on_unreachable")
_KEYS = ("msg", "exception", "module_stderr")
# No "t", so that no generated text can spell "no task failed".
# Every other separator that splitlines() honours is in here too.
_LINE = st.text(alphabet="abc XY:|()\r\x0b\x0c\x1c\x85\u2028\u2029", max_size=8)
_EVENTS = st.lists(
    st.fixed_dictionaries({
        "event": st.sampled_from((*_FAILURES, "runner_on_ok", "runner_retry")),
        "event_data": st.fixed_dictionaries(
            {
                "res": st.fixed_dictionaries(
                    {},
                    optional=dict.fromkeys(
                        _KEYS, st.lists(_LINE, max_size=4).map("\n".join)
                    ),
                )
            },
            optional={"task": _LINE},
        ),
    }),
    max_size=5,
)


def _entries(report: str) -> list[str]:
    """Split a report at its margin, and remove the continuation indent."""
    entries: list[str] = []
    assert report.splitlines() == report.split("\n"), "another separator survived"
    for line in report.split("\n"):
        if line.startswith("    "):
            entries[-1] += "\n" + line.removeprefix("    ")
        else:
            entries.append(line)
    return entries


@given(events=_EVENTS)
@example(events=[{"event": "runner_on_failed", "event_data": {"res": {}}}])
@example(events=[_failed("a", msg="b", module_stderr="Xa:\n  Ya\n\nXY\n")])
@example(events=[_failed("    a", msg="b")])
@example(events=[_failed("    ", msg="b")])
@example(events=[_failed("a\r\x0c    b\u2028c", msg="d\x85e")])
def test_every_failure_has_an_entry_of_its_own(events: list[RunnerEvent]) -> None:
    """Failures alone are reported, in order, with all that each one said."""
    failed = [event for event in events if event["event"] in _FAILURES]

    report = failure_report(events)

    assert ("no task failed" in report) == (not failed), report
    entries = _entries(report) if failed else []
    assert len(entries) == len(failed), report
    for entry, event in zip(entries, failed, strict=True):
        data = typ.cast("dict[str, object]", event["event_data"])
        result = event_result(event)
        said = [str(result[key]) for key in _KEYS if result.get(key)]
        task = "\n".join(str(data.get("task") or "").strip().splitlines())
        assert entry.startswith(f"{task or '(unnamed task)'}: "), entry
        for message in said:
            assert "\n".join(message.splitlines()) in entry, entry
        assert said or entry.endswith(": (no message)"), entry
