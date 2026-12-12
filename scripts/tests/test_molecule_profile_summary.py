"""What the published timing summary must say about a run it could measure.

The summary is the only place a reader meets three different durations at once,
so the failures worth testing are the ones where they are confused: a total
that reads as wall-clock when the scenarios overlapped, a repeated task name
that hides one of its occurrences, an unmeasured figure that reads as a fast
one. Each case here sets up one such confusion about a run whose evidence
arrived, and asserts the summary does not make it.

What the summary must say when a figure is *missing* is covered in
:mod:`test_molecule_profile_summary_missing`.
"""

from __future__ import annotations

import re
import typing as typ

import pytest
from molecule_profile_cases import (
    COMPLETE_ACTION,
    FAILURE_CASE,
    INCOMPLETE_CASE,
    SUCCESS_CASE,
    log,
    recorded,
    timestamp,
)
from molecule_profile_parser import parse_scenario_log
from molecule_profile_summary import (
    CONCURRENCY_CAVEAT,
    RUN_CAVEAT,
    SLOWEST_TASK_LIMIT,
    ScenarioReading,
    overlapping_seconds,
    render_report,
    slowest_tasks,
)
from molecule_profile_summary_fixtures import reading

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from syrupy.assertion import SnapshotAssertion


def two_plays(*, first: str = "First play", second: str = "Second play") -> str:
    """Return a log of two plays each running one task of the same name.

    The two tasks share a name deliberately: a summary that keyed tasks by
    name alone would report one row where two tasks ran.

    Returns
    -------
    str
        The log text.
    """
    return log(
        "INFO     [demo > converge] Executing",
        f"TASK [{first}] ***********************************",
        timestamp("0:00:01.000", "0:00:01.000"),
        f"TASK [{second}] **********************************",
        timestamp("0:00:02.000", "0:00:03.000"),
        "TASKS RECAP *************************************",
        timestamp("0:00:04.000", "0:00:07.000"),
        "=================================================",
        f"{second} ------------------------------------------ 4.00s",
        f"{first} ------------------------------------------- 2.00s",
        "INFO     [demo > converge] Executed: Successful",
    )


def test_the_summary_reports_all_three_durations(snapshot: SnapshotAssertion) -> None:
    """Task, scenario and run durations must appear as three facts.

    They answer different questions -- what the tasks cost, what one
    scenario's process cost, and what the gate cost -- and the scenario's
    unattributed time is the gap between the first two. A summary that showed
    fewer would leave a reader unable to tell unmeasured bookkeeping from
    unmeasured work.

    An action's own elapsed time is a fourth figure the reading carries and
    this report does not print, so it is deliberately not asserted here.

    The figures are derived here and the rendering is pinned, so a summary that
    reported the right numbers under the wrong labels, or dropped one of the
    three, differs from the snapshot instead of slipping past a substring probe.
    """
    readings = [reading("molecule-scenario-demo-rocky10", COMPLETE_ACTION)]
    report = render_report(readings, run_seconds=120.0)

    assert overlapping_seconds(readings) == pytest.approx(30.0), (
        "the scenario's process duration must be what the summary totals"
    )
    assert readings[0].profile.measured_seconds == pytest.approx(6.0), (
        "the tasks the callback closed must be what the summary measures"
    )
    assert report == snapshot, "the summary must keep the shape a reader compares"


def test_concurrent_scenario_durations_are_never_labelled_as_wall_clock() -> None:
    """The summed scenario durations must carry their concurrency caveat.

    The scenarios run under a bounded worker pool, so their durations overlap
    and their sum is not a clock reading. Printing it without saying so would
    let a reader quote it as the gate's elapsed time -- and as billed time.
    """
    readings = [
        reading("molecule-scenario-a-rocky10", COMPLETE_ACTION, process_seconds=100.0),
        reading("molecule-scenario-b-rocky10", COMPLETE_ACTION, process_seconds=100.0),
    ]
    report = render_report(readings, run_seconds=140.0)

    assert overlapping_seconds(readings) == pytest.approx(200.0), (
        "the sum must be the scenarios' own durations"
    )
    assert CONCURRENCY_CAVEAT in report, (
        "a sum of overlapping durations must state that it is neither "
        "wall-clock nor billed time"
    )
    assert "- Run duration: 140.0s" in report, (
        "the gate's own figure must be reported separately from the sum"
    )


def test_the_run_caveat_names_what_the_run_duration_includes() -> None:
    """The gate's duration must say it covers more than the scenarios.

    A reader comparing the run figure against the scenario work would
    otherwise attribute the difference to the scenarios.
    """
    report = render_report(
        [reading("molecule-scenario-demo-rocky10", COMPLETE_ACTION)],
        run_seconds=120.0,
    )

    assert RUN_CAVEAT in report, (
        "the run duration must state what it includes beyond the scenarios"
    )


def test_repeated_task_names_are_kept_apart_by_position() -> None:
    """Two tasks sharing a name must produce two rows, not one.

    A scenario may run the same banner in two plays, and a summary that keyed
    tasks by name would silently drop one of them -- and rank the survivor's
    duration as though it were the only occurrence.
    """
    profile = parse_scenario_log(two_plays())
    rows = slowest_tasks([
        ScenarioReading(target="t", outcome="success", profile=profile)
    ])

    assert len(rows) == 2, "two tasks sharing a name must yield two rows"
    assert [row.task.ordinal for row in rows] == [1, 0], (
        "the rows must keep the two occurrences apart by ordinal"
    )
    assert sorted(row.seconds for row in rows) == pytest.approx([2.0, 4.0]), (
        "each occurrence must keep its own duration"
    )


def test_multiple_plays_are_attributed_to_their_own_tasks() -> None:
    """A task in a later play must not be read as an earlier one's repeat.

    The callback's summary is sorted by duration, so the only reliable key is
    the position the banners established.
    """
    profile = parse_scenario_log(two_plays(first="Slow task", second="Quick task"))
    rows = slowest_tasks([
        ScenarioReading(target="t", outcome="success", profile=profile)
    ])
    by_name = {row.task.name: row.seconds for row in rows}

    assert by_name == {"Quick task": 4.0, "Slow task": 2.0}, (
        "each play's task must carry the duration the callback clocked for it"
    )


def test_the_slowest_task_table_is_bounded() -> None:
    """The table must hold no more rows than its stated limit.

    The limit is part of the contract: the summary is bounded so it stays
    readable in a run's summary page, and a table that grew with the number of
    tasks would push the durations a reader came for off the page.
    """
    lines = ["INFO     [demo > converge] Executing"]
    banners = [f"TASK [Task {index}] ***" for index in range(SLOWEST_TASK_LIMIT + 5)]
    for index, banner in enumerate(banners):
        lines += [banner, timestamp(f"0:00:{index:02d}.000", f"0:00:{index:02d}.000")]
    lines += ["TASKS RECAP ***", timestamp("0:00:20.000", "0:00:20.000")]
    lines += [
        f"Task {index} ---------------------------------- {index / 100:.2f}s"
        for index in range(SLOWEST_TASK_LIMIT + 5)
    ]
    profile = parse_scenario_log(log(*lines))
    assert (
        sum(
            task.seconds is not None
            for action in profile.actions
            for task in action.tasks
        )
        == SLOWEST_TASK_LIMIT + 5
    ), "the fixture must measure more tasks than the display limit"
    rows = slowest_tasks([
        ScenarioReading(target="t", outcome="success", profile=profile)
    ])

    assert len(rows) == SLOWEST_TASK_LIMIT, (
        "the slowest-task table must be bounded by its stated limit"
    )


def test_an_incomplete_run_reports_the_missing_measurements(
    snapshot: SnapshotAssertion,
) -> None:
    """A cut-short scenario must name what it could not measure.

    The failing run's evidence is the one a reader most needs, so an
    interrupted action must be reported as unfinished rather than omitted --
    otherwise its tasks would read as tasks that cost nothing.

    Each figure the run never measured is asserted to be absent from the
    summary as a *number* here, because the rendering below is only readable if
    the limitations it lists are the ones this evidence actually has.
    """
    interrupted = reading(
        "molecule-scenario-demo-rocky10",
        recorded(INCOMPLETE_CASE),
        outcome=None,
        process_seconds=None,
    )
    report = render_report([interrupted])

    assert interrupted.profile.interrupted_actions, (
        "the cut-short action must be readable from the log this case records"
    )
    assert "120.0s" not in report and "30.0s" not in report, (
        "an unmeasured duration must not be rendered as a measured one"
    )
    assert report == snapshot, "the summary must keep the shape a reader compares"


def test_the_scenario_table_keeps_every_scenario_in_order() -> None:
    """Each scenario must appear once, in the order the evidence was read.

    The order is the scheduled target order, so a reader can compare two runs'
    tables row by row.
    """
    targets = [
        "molecule-scenario-a-rocky10",
        "molecule-scenario-b-rocky10",
        "molecule-scenario-c-rocky10",
    ]
    report = render_report(
        [
            reading(target, COMPLETE_ACTION, process_seconds=float(index + 1))
            for index, target in enumerate(targets)
        ],
        run_seconds=40.0,
    )
    positions = [report.index(f"`{target}`") for target in targets]

    assert positions == sorted(positions), (
        "the scenario rows must keep the order the evidence was read in"
    )


def test_a_task_name_with_a_pipe_does_not_add_a_column() -> None:
    """A task name must not be able to break the table it is rendered into.

    Ansible prints a task name as the playbook wrote it, so a name that
    templates a Jinja filter -- ``Render {{ pkg | default('curl') }}`` --
    arrives carrying a pipe. Rendered raw into a pipe-delimited row, that cell
    splits in two: every value after it shifts one column left, and a reader
    sees the duration under `Handler` and a handler flag with no heading. The
    row still looks like a row, which is what makes it worth a test.

    The assertion is on the column count rather than on the escape itself. An
    escaped pipe is still a pipe to anyone counting characters, and what the
    table has to preserve is that a Markdown parser splitting the row on
    unescaped pipes finds the six cells the header declares.
    """
    lines = [
        "INFO     [demo > converge] Executing",
        "TASK [Render {{ pkg | default('curl') }}] ***",
        timestamp("0:00:00.500", "0:00:00.500"),
        "TASKS RECAP ***",
        timestamp("0:00:01.000", "0:00:01.000"),
        "Render {{ pkg | default('curl') }} --- 0.50s",
    ]
    report = render_report(
        [
            ScenarioReading(
                target="t",
                outcome="success",
                profile=parse_scenario_log(log(*lines), process_seconds=30.0),
            )
        ],
        run_seconds=40.0,
    )
    row = next(
        line for line in report.splitlines() if line.startswith("| `t` | converge |")
    )
    header = next(
        line for line in report.splitlines() if line.startswith("| Scenario | Action |")
    )
    unescaped = re.compile(r"(?<!\\)\|")

    assert len(unescaped.findall(row)) == len(unescaped.findall(header)), (
        f"the row must keep the header's column count; header={header!r} row={row!r}"
    )
    assert row.count(r"\|") == 1, (
        "the pipe in the task name must be escaped rather than dropped or doubled"
    )


def test_the_report_is_stable_across_readings_of_the_same_logs() -> None:
    """Rendering the same evidence twice must produce the same summary.

    A comparison between two runs is a diff, so the rendering has to be
    deterministic: an unstable order would make every diff noisy.
    """
    readings: cabc.Sequence[ScenarioReading] = [
        reading("molecule-scenario-a-rocky10", recorded(SUCCESS_CASE)),
        reading("molecule-scenario-b-rocky10", recorded(FAILURE_CASE)),
    ]

    assert render_report(readings, run_seconds=100.0) == render_report(
        readings, run_seconds=100.0
    ), "the summary must render identically for identical evidence"
