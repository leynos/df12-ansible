"""What a retained log holding several actions must read as.

``test_molecule_profile_parser_properties`` pins one action at a time. These
tests pin the seams between actions, where evidence can reach the wrong one: a
repeated action name, a play that prints no timestamp line, and an interrupted
action followed by the cleanup that still runs.
"""

from __future__ import annotations

import typing as typ

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from molecule_profile_parser import parse_scenario_log
from molecule_profile_parser_strategies import TOLERANCE, seconds
from molecule_profile_scenario_strategies import ExpectedAction, scenario_logs

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from molecule_profile_parser import ActionRecord

_MARKER = "INFO     [demo > converge] Executing"
_BANNER = "TASK [Apply the role] ***"
_TIMESTAMP = "Monday 12 October 2026  10:46:02 +0200 (0:00:00.500)        0:00:02.000"


def _reading(action: ActionRecord) -> ExpectedAction:
    """Return a parsed action in the shape the generator describes."""
    return ExpectedAction(
        name=action.action,
        task_names=[task.name for task in action.tasks],
        durations=[task.seconds for task in action.tasks],
        outcome=action.outcome,
    )


def _shape(action: ExpectedAction) -> tuple[object, ...]:
    """Return everything about an action that compares exactly."""
    closures = [duration is None for duration in action.durations]
    return action.name, action.task_names, closures, action.outcome


def _closed(actions: cabc.Iterable[ExpectedAction]) -> list[float]:
    """Return every closed task's duration, in the order the tasks ran."""
    return [
        duration
        for action in actions
        for duration in action.durations
        if duration is not None
    ]


@given(scenario_logs())
@settings(max_examples=100)
def test_each_task_stays_with_the_action_that_ran_it(
    generated: tuple[str, list[ExpectedAction]],
) -> None:
    """A task's name and duration must belong to the action that ran it.

    A retained log holds every action in one file, the same task and action
    names recur across them, and a play boundary prints no timestamp line. A
    reader that kept one positional list across any of those seams would give
    a task the duration of a task in another play or another action.
    """
    log, expected = generated
    read = [_reading(action) for action in parse_scenario_log(log).actions]

    assert [_shape(action) for action in read] == [
        _shape(action) for action in expected
    ], "each action must hold its own tasks, outcome and unclosed task"
    assert seconds(_closed(read)) == _closed(expected), (
        "each closed task must carry its own duration"
    )


@given(scenario_logs(), st.integers(min_value=0, max_value=20))
@settings(max_examples=100)
def test_an_interrupted_action_stays_incomplete_beside_its_cleanup(
    generated: tuple[str, list[ExpectedAction]], overhead_seconds: int
) -> None:
    """A later action's evidence must not complete an interrupted one.

    Cleanup runs after an interrupted action and writes its own summary and
    outcome. If either attached to the unfinished action, or the scenario's
    overhead were derived past its unclosed task, the run would read as whole.
    """
    log, expected = generated
    is_complete = [None not in action.durations for action in expected]
    wanted_overhead = (
        pytest.approx(overhead_seconds, rel=0, abs=TOLERANCE)
        if all(is_complete)
        else None
    )
    profile = parse_scenario_log(
        log, process_seconds=sum(_closed(expected)) + overhead_seconds
    )

    assert [action.is_complete for action in profile.actions] == is_complete, (
        "only an action that printed its own summary may read as complete"
    )
    assert profile.unmeasured_seconds == wanted_overhead, (
        "overhead must be withheld while any task in the scenario is unmeasured"
    )


def test_an_interrupted_action_keeps_its_latest_elapsed_value() -> None:
    """A partial action reports how far it got, not that it has no figure."""
    log = "\n".join((_MARKER, _BANNER, _TIMESTAMP, ""))

    action = parse_scenario_log(log).actions[0]

    assert not action.is_complete, "this action never printed its summary"
    assert action.elapsed_seconds == pytest.approx(2.0), (
        "the latest timestamp line's elapsed value must be retained"
    )


def test_an_action_without_a_timestamp_has_no_elapsed_value() -> None:
    """An action the callback never timed must not report a zero."""
    log = "\n".join((_MARKER, _BANNER, ""))

    assert parse_scenario_log(log).actions[0].elapsed_seconds is None, (
        "elapsed time is unavailable until a timestamp line is printed"
    )
