"""What the summary says when a figure it would report does not exist.

Two different runs produce no measurement for the same table cell, and the
summary has to keep them apart from a *measured* zero. A gate killed before
its telemetry closed has no run duration; an action whose playbook never ran
has no task time; a scenario whose every action was Molecule's own bookkeeping
never had a task to time at all. Reporting any of those as ``0.0s`` would read
as a fast run rather than as an unmeasured one, so each case below asserts the
figure is reported as unavailable -- and, where the evidence supports it, that
the summary's limitations say why.

The complete-run rendering, including its pinned snapshots, is covered in
:mod:`test_molecule_profile_summary`.
"""

from __future__ import annotations

import typing as typ

from molecule_profile_cases import COMPLETE_ACTION, FAILURE_CASE, log, recorded
from molecule_profile_summary import (
    ScenarioReading,
    render_report,
    unavailable_count,
)
from molecule_profile_summary_fixtures import reading

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


def test_a_run_that_recorded_no_duration_says_so() -> None:
    """A gate killed before it finished must not report a zero run duration.

    The run figure comes from the scheduler's closing telemetry, so a killed
    gate has none -- and reporting ``0.0s`` would read as a fast run rather
    than as an unmeasured one.
    """
    report = render_report(
        [reading("molecule-scenario-demo-rocky10", COMPLETE_ACTION)], run_seconds=None
    )

    assert "- Run duration: unavailable" in report, (
        "an unrecorded run duration must be reported as unavailable"
    )
    assert "recorded no run duration" in report, (
        "the limitations must say the gate's own time is unmeasured"
    )


def test_a_scenario_whose_actions_timed_no_task_is_not_a_zero(
    snapshot: SnapshotAssertion,
) -> None:
    """A failed action with no tasks must not read as a fully measured zero.

    This is the shape a scenario takes when its container never started: the
    ``create`` action opens, reports its failure, and no playbook runs, so the
    action has no tasks and no summary. It is not *interrupted* -- nothing was
    cut short, there simply was nothing -- and the scenario is not *untimed*,
    because it retained an action. Left at that, both figures a reader uses to
    spot missing evidence read as measured: a task time summed over nothing,
    and a `Missing` column that says nothing is missing.

    ``0.0s`` there is precisely the confusion the summary exists to prevent:
    it reads as a scenario that ran fast rather than as one that never
    produced a timing, and #287 requires an unavailable measurement to be
    reported as unavailable rather than as zero.

    The whole rendering is pinned rather than probed for the three phrases it
    must contain: the row, the totals and the limitations that explain them
    are one contract, and a summary that got two of the three right would
    still describe the run wrongly.
    """
    failed_start = log(
        "INFO     [demo > create] Executing",
        "ERROR    Failed to create container",
        "INFO     [demo > create] Executed: Failed (the container could not start)",
    )
    report = render_report(
        [
            reading(
                "molecule-scenario-demo-rocky10",
                failed_start,
                outcome="failure",
                process_seconds=240.0,
            )
        ],
        run_seconds=305.7,
    )

    assert "| 0.0s |" not in report, (
        "a scenario that measured no task must not report zero seconds of work"
    )
    assert "produced a task" in report, (
        "the limitations must say the task time is unmeasured rather than zero"
    )
    assert report == snapshot, "the summary must keep the shape a reader compares"


def test_a_scenario_that_died_in_its_first_task_has_no_task_time() -> None:
    """A task left open by a failed action must not sum to zero seconds.

    This is the ordinary way a scenario fails: the container starts, the
    playbook begins, its first task fails, and Molecule abandons the action
    before the callback closes it. The callback writes a task's duration on the
    line *after* its banner, so that task has no duration -- it is recorded and
    unmeasured at once.

    Summing only the measured tasks therefore gives ``0.0``, and a reader
    comparing runs would see the scenario that died instantly ranked beside a
    scenario that ran quickly, with a `Missing` column claiming its evidence is
    complete. The task *timings* are its missing figure, and the interrupted
    action is reported beside them.
    """
    report = render_report(
        [
            reading(
                "molecule-scenario-demo-rocky10",
                log(
                    "INFO     [demo > converge] Executing",
                    "TASK [First task] *******************************",
                    'fatal: [demo]: FAILED! => {"msg": "boom"}',
                ),
                outcome="failure",
                process_seconds=90.0,
            )
        ],
        run_seconds=305.7,
    )

    assert "| 0.0s |" not in report, (
        "a task left unmeasured must not be reported as zero seconds of work"
    )
    assert "| failure | 90.0s | unavailable | unavailable " in report, (
        "the scenario's task time and unattributed time must both be unavailable"
    )
    assert "task timings, interrupted action |" in report, (
        "the scenario must be reported as missing its timings and cut short"
    )


def test_a_scenario_of_only_bookkeeping_actions_is_still_unmeasured() -> None:
    """Molecule's own actions must not pass as a measured scenario.

    A scenario whose every action is Molecule's bookkeeping -- a ``syntax``
    check, a ``dependency`` with nothing to install, a ``destroy`` the run
    skipped -- never had a task to time. Its evidence is complete and empty at
    once, and that is exactly why it must not be summed as a zero: the
    rendering cannot tell it apart from a scenario whose playbook output was
    lost, so the only honest figure for both is ``unavailable``.

    Every real scenario in the retained runs carries those actions, so this is
    the shape the reporting path meets on every ordinary success as well as on
    a scenario that died before its first task.
    """
    bookkeeping = log(
        "INFO     [demo > dependency] Executing",
        "WARNING  [demo > dependency] Executed: 2 missing",
        "INFO     [demo > syntax] Executing",
        "INFO     [demo > syntax] Executed: Successful",
    )
    report = render_report(
        [
            reading(
                "molecule-scenario-demo-rocky10",
                bookkeeping,
                outcome="failure",
                process_seconds=12.5,
            )
        ],
        run_seconds=305.7,
    )

    assert "| failure | 12.5s | unavailable | unavailable | task timings |" in report, (
        "bookkeeping-only evidence must report no measured task time"
    )
    assert "interrupted action" not in report, (
        "Molecule's own actions must not read as interrupted"
    )


def test_a_transcript_that_was_not_retained_carries_no_task_time() -> None:
    """A scenario with no readable log must report no task time, not zero.

    The log is the only source of task timings. A scenario whose log did not
    survive, or did not survive intact enough to read, has complete evidence
    about nothing -- so the figure is unavailable rather than a fast run.
    """
    report = render_report(
        [
            reading(
                "molecule-scenario-demo-rocky10",
                "",
                outcome="failure",
                process_seconds=45.0,
            )
        ],
        run_seconds=100.0,
    )

    assert "| failure | 45.0s | unavailable |" in report, (
        "a scenario with no readable transcript must report no task time"
    )
    assert "- Measured task time: unavailable" in report, (
        "the run's measured task time must be unavailable when nothing was timed"
    )


def test_no_retained_logs_is_reported_rather_than_rendered_as_zero() -> None:
    """An empty log directory must produce a statement, not an empty table.

    A reader meeting a summary of no scenarios has to be able to tell that
    nothing was retained from that nothing was measured.
    """
    report = render_report(())

    assert "No scenario logs were retained" in report, (
        "an empty run must say so rather than render an empty table"
    )
    assert "| --- |" not in report, "an empty run must not render a table header"
    assert "0.0s" not in report, "a run with no evidence must not report a zero"


def test_scenarios_without_durations_are_counted_not_omitted() -> None:
    """The count of unmeasured scenarios must include every such scenario."""
    readings: list[ScenarioReading] = [
        reading("molecule-scenario-a-rocky10", COMPLETE_ACTION, process_seconds=None),
        reading("molecule-scenario-b-rocky10", COMPLETE_ACTION, process_seconds=10.0),
    ]

    assert unavailable_count(readings) == 1, (
        "only the scenario without a duration may be counted"
    )
    assert "1 of 2 scenarios have no recorded process duration" in render_report(
        readings, run_seconds=20.0
    ), "the limitations must count how many scenarios went unmeasured"


def test_a_failed_scenario_is_never_reported_as_an_absent_one() -> None:
    """A recorded failure must reach the table as a failure.

    The log does not carry the scenario's status, so the outcome comes from
    the scheduler's telemetry. A summary that dropped it would leave a reader
    unable to tell a failure from a run whose status was never recorded.
    """
    report = render_report(
        [
            reading(
                "molecule-scenario-system-rocky10",
                recorded(FAILURE_CASE),
                outcome="failure",
                process_seconds=91.2,
            )
        ],
        run_seconds=305.7,
    )

    assert "| `molecule-scenario-system-rocky10` | failure |" in report, (
        "the failing scenario's row must carry its recorded outcome"
    )
    assert "truncated summary" not in report, (
        "the failure capture includes a complete recap and must not be marked truncated"
    )
    assert "ordinary : Render the marker file" in report, (
        "the failed task must remain visible in the measured task table"
    )


def test_a_duration_below_the_printed_resolution_is_not_a_zero() -> None:
    """A measured duration under 0.05 s must not print as ``0.0s``.

    The report prints one decimal place, so a duration of 0.027 s rounds to
    ``0.0s`` -- which is precisely the reading this module exists to prevent,
    because a measured duration then looks like no measurement at all. The
    figure is reported as below the resolution instead. The task-timing column
    of the incomplete run's pinned snapshot carries the same case; this is the
    named assertion beside it.
    """
    report = render_report(
        [reading("molecule-scenario-demo-rocky10", COMPLETE_ACTION)], run_seconds=0.027
    )

    assert "- Run duration: <0.1s" in report, (
        "a non-zero duration below the resolution must be reported as less than it"
    )
    assert "- Run duration: 0.0s" not in report, (
        "a measured duration must never be rendered as an unmeasured one"
    )
