"""The recorded transcripts, read as the readings a comparison consumes.

These samples are real runs, so they are the evidence that the parser agrees
with ``ansible.posix.profile_tasks`` rather than only with the logs a test
wrote. Each is read as the action matrix a comparison consumes, and the samples
include both the boxed shape a developer's shell produces and the plain shape
a CI job retains, exercising real output nobody adjusted to suit the parser.
"""

from __future__ import annotations

import typing as typ

import pytest
from molecule_profile_cases import (
    ANSI_ESCAPE,
    COLOURED_CASE,
    FAILURE_CASE,
    INCOMPLETE_CASE,
    RECORDED_CASES,
    SUCCESS_CASE,
)
from molecule_profile_cases import recorded as _recorded
from molecule_profile_cases import task_rows as _task_rows
from molecule_profile_parser import parse_scenario_log

if typ.TYPE_CHECKING:
    from molecule_profile_parser import ScenarioProfile
    from syrupy.assertion import SnapshotAssertion


def _actions(profile: ScenarioProfile) -> list[str]:
    """Return each action's name, in the order the log read them."""
    return [action.action for action in profile.actions]


def _action_shape(
    profile: ScenarioProfile,
) -> list[tuple[str, int | None, float | None]]:
    """Return what each action reports, in the order the log read them."""
    return [
        (action.action, action.summary_rows, action.elapsed_seconds)
        for action in profile.actions
    ]


def _task_shape(
    profile: ScenarioProfile,
) -> list[tuple[int, str, float | None]]:
    """Return every task's position, name and duration, in read order."""
    return [
        (task.ordinal, task.name, task.seconds)
        for action in profile.actions
        for task in action.tasks
    ]


@pytest.mark.parametrize("case", RECORDED_CASES)
def test_a_recorded_transcript_reads_as_it_was_recorded(
    case: str, snapshot: SnapshotAssertion
) -> None:
    """The retained samples must keep reading as they did when recorded.

    These samples are what the summary's rendering and the comparison
    procedure are written against, so a sample that stops reading the way it
    did is a defect in the evidence rather than only in a fixture.
    """
    profile = parse_scenario_log(_recorded(case))

    assert profile.actions, "a recorded scenario must report at least one action"
    reading = {
        "scenario": profile.scenario,
        "actions": [
            {
                "action": action.action,
                "ordinal": action.ordinal,
                "outcome": action.outcome,
                "complete": action.is_complete,
                "truncated": action.is_summary_truncated,
                "summary_rows": action.summary_rows,
                "elapsed": action.elapsed_seconds,
                "tasks": _task_rows(profile, action.ordinal),
            }
            for action in profile.actions
        ],
    }
    assert reading == snapshot, f"{case} must read as it did when recorded"


def test_a_recorded_coloured_sample_reads_as_its_stripped_form_does() -> None:
    """A recorded coloured run must read the same however colour is removed.

    The coloured sample was captured from a real run, so it carries the shapes
    a synthetic case does not: the border's own colour, a payload opening its
    colour after the border, and a command's output broken across lines the
    writer never boxed. Reading it with colour already removed and reading it
    with the parser's own removal must agree, or one of the two paths is
    losing a line that carries a duration.
    """
    coloured = _recorded(COLOURED_CASE)
    already_stripped = "\n".join(
        ANSI_ESCAPE.sub("", line) for line in coloured.splitlines()
    )
    from_coloured = parse_scenario_log(coloured)
    from_stripped = parse_scenario_log(already_stripped)

    assert _actions(from_coloured) == _actions(from_stripped), (
        "colour must not change which actions are read"
    )
    assert _action_shape(from_coloured) == _action_shape(from_stripped), (
        "colour must not change what an action reports"
    )
    assert _task_shape(from_coloured) == _task_shape(from_stripped), (
        "colour must not change which tasks are read or their durations"
    )


def test_a_recorded_run_reports_both_plays_in_one_action() -> None:
    """Both of a playbook's plays must land in the one action that ran them.

    The converged playbook runs two plays -- the role, then a confirmation that
    renders the marker again -- so the same tasks are raised twice within one
    action. A reader that treated a play boundary as an action boundary would
    split one action's cost, or drop the second play's tasks.
    """
    converge = parse_scenario_log(_recorded(SUCCESS_CASE)).actions[2]

    assert converge.action == "converge", "the recorded action must be converge"
    play_tasks = [
        "Apply the ordinary role",
        "ordinary : Render the marker file",
        "ordinary : Inspect the marker file",
        "ordinary : Assert the marker file is present",
        "ordinary : Note the marker was rendered",
    ]
    assert [task.name for task in converge.tasks] == play_tasks * 2, (
        "both plays' tasks must be read, in banner order, behind the one action"
    )
    assert [task.name for task in converge.tasks if task.is_handler] == [
        "ordinary : Note the marker was rendered",
        "ordinary : Note the marker was rendered",
    ], "the handler must be read where it ran, not as an action of its own"


def test_a_recorded_interruption_is_marked_incomplete() -> None:
    """An interrupted scenario must be reported as incomplete and unmeasured.

    The recorded interruption stops after the first changed task, so the
    converge action's last task has no duration and its overhead cannot be
    derived. Reporting either as a number would be inventing evidence.
    """
    profile = parse_scenario_log(_recorded(INCOMPLETE_CASE), process_seconds=120.0)
    action = profile.actions[2]

    assert action.outcome is None, "an interrupted action reports no outcome"
    assert not action.is_complete, "an interrupted action is not complete"
    assert action.tasks[-1].seconds is None, (
        "the task the callback never closed must be unmeasured, never zero"
    )
    assert action.measured_seconds < 1.0, (
        "only the closed tasks may contribute to the measured time"
    )
    assert profile.unmeasured_seconds is None, (
        "an interrupted run has no attributable overhead"
    )


def test_a_recorded_failure_keeps_its_failure_status() -> None:
    """A failed scenario must read as failed, with what ran still measured.

    The recorded failure converges two tasks before failing, and then destroys.
    The reading must keep the failure, the tasks that did run, and the cleanup
    that followed it.
    """
    profile = parse_scenario_log(_recorded(FAILURE_CASE))
    converge = profile.actions[2]

    assert converge.outcome == "Failed", "the failure must survive the reading"
    assert converge.action == "converge", "the failed action must be named"
    assert [task.name for task in converge.tasks] == [
        "Apply the ordinary role",
        "ordinary : Render the marker file",
    ], "the tasks that ran before the failure must still be measured"
    assert [action.action for action in profile.actions] == [
        "dependency",
        "syntax",
        "converge",
        "dependency",
        "cleanup",
        "destroy",
    ], "the cleanup that followed the failure must still be read"
