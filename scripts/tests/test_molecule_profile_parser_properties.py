"""What every log the scheduler can retain must read as.

The example tests in ``test_molecule_profile_parser_presentation`` and its
siblings pin what a handful of hand-built logs read as. This module pins what
every log the scheduler can retain *must* read as, over the shape of the log
rather than only over its values; the logs themselves are drawn by
``molecule_profile_parser_strategies``.

Three rules carry the weight.

A log is read for the *tasks it ran*, so the number of tasks read must be the
number of banners written, in the order they were written, and each task's
duration must be the duration the callback reported for it -- never its
neighbour's. An off-by-one here yields a plausible profile that is wrong
everywhere, which is why the generator supplies a distinct duration per task:
with distinct values, a shift cannot pass unnoticed.

A log is read for the *time it measured*, so the sum of the tasks read must be
the sum of the durations the callback closed, and a task the log never closed
must be absent rather than zero. Reporting an unclosed task as free would
understate the scenario and overstate its overhead.

A log is read *whatever shape it was retained in*, so the boxed form of a log
must read as its plain twin does, and the coloured form as its uncoloured one.
Those are what CI and a developer's terminal produce from the same run, and the
CI evidence is compared against developer measurements, so a difference between
them would be a difference in the comparison rather than in the scenario.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from molecule_profile_parser import (
    ACTION_UNAVAILABLE,
    parse_scenario_log,
    read_log_lines,
)
from molecule_profile_parser_strategies import (
    TOLERANCE,
    action_logs,
    boxed_text,
    coloured_text,
    interrupted,
    seconds,
)


@given(action_logs())
@settings(max_examples=100)
def test_every_task_reads_the_duration_the_callback_reported(
    generated: tuple[str, list[float]],
) -> None:
    """Each task must carry its own duration, in the order it ran.

    A retained log is read for what ran and what it cost, so the reading must
    keep both the order and the cost of every task. The durations are distinct,
    so a reader that shifted the sequence by one task -- the mistake the
    callback's own output invites, since its timestamp line names the previous
    task -- would miss every task instead of matching its neighbour.
    """
    log, durations = generated
    action = parse_scenario_log(log).actions[0]

    assert [task.name for task in action.tasks] == [
        line.split("[", 1)[1].split("]", 1)[0]
        for line in log.splitlines()
        if line.startswith("TASK [")
    ], "the tasks must be read in banner order"
    assert seconds([task.seconds for task in action.tasks]) == durations, (
        "each task must carry the duration the callback closed it with"
    )
    assert action.measured_seconds == pytest.approx(
        sum(durations), rel=0, abs=TOLERANCE
    ), "the measured time must be the sum of the durations read"
    assert action.unmeasured_tasks == (), "every task in this log was closed"


@given(action_logs())
@settings(max_examples=100)
def test_a_task_the_log_never_closed_is_absent_rather_than_zero(
    generated: tuple[str, list[float]],
) -> None:
    """A truncated log must leave its trailing task unmeasured.

    A log can be cut short: the scenario is killed, the disk fills, or the
    retention step copies what had been written. Whatever remains of a task the
    callback never closed has no duration, and reporting it as zero would read
    as "this task was free" and understate both the task and the scenario.
    """
    log, _ = generated
    action = parse_scenario_log(interrupted(log)).actions[0]

    assert not action.is_complete, "a log without the summary is incomplete"
    assert action.unmeasured_tasks, "the interrupted task must be reported"
    assert [task.seconds for task in action.unmeasured_tasks] == [None], (
        "an unmeasured task must carry no duration rather than zero"
    )
    assert action.tasks[-1].seconds is None, (
        "the task the callback never closed is the one left unmeasured"
    )
    assert action.measured_seconds == pytest.approx(
        sum(task.seconds for task in action.tasks if task.seconds is not None),
        rel=0,
        abs=TOLERANCE,
    ), "the measured time must count only the tasks that were closed"


@given(action_logs())
@settings(max_examples=50)
def test_the_boxed_shape_reads_as_the_plain_one(
    generated: tuple[str, list[float]],
) -> None:
    """A log's shape must not change what it reports.

    Molecule borders and wraps playbook output when it renders markup, which
    depends on the terminal and the colour variables rather than on the
    scenario. The retained CI log is plain and a developer's is boxed, and the
    two are compared, so a reading that depended on the shape would report a
    difference in the comparison rather than in the run.
    """
    log, _ = generated
    plain = parse_scenario_log(log)
    boxed = parse_scenario_log(boxed_text(log))

    assert boxed.actions == plain.actions, (
        "the border must not change any action's reading"
    )
    assert [line.text for line in read_log_lines(boxed_text(log))] == [
        line.text for line in read_log_lines(log)
    ], "the border must be stripped rather than change a line's text"


@given(action_logs())
@settings(max_examples=50)
def test_the_coloured_shape_reads_as_the_plain_one(
    generated: tuple[str, list[float]],
) -> None:
    """A run that rendered colour must read as one that did not.

    Molecule draws the border dim and resets the colour before the border's
    own space, so the escapes land between the box glyph and the padding
    rather than before the line -- and a coloured payload opens its colour
    straight after the border. Colour therefore sits on both sides of the
    glyph, where a reader that only allowed escapes ahead of it would take the
    coloured border for ordinary text, lose the border, and with it every
    duration the bordered lines carry.
    """
    log, _ = generated
    plain = parse_scenario_log(log)
    coloured = parse_scenario_log(coloured_text(log))

    assert coloured.actions == plain.actions, (
        "colour must not change any action's reading"
    )
    assert [line.text for line in read_log_lines(coloured_text(log))] == [
        line.text for line in read_log_lines(log)
    ], "colour must leave the line's own text rather than become part of it"


@given(st.text(max_size=200))
@settings(max_examples=200)
def test_any_text_reads_without_raising(text: str) -> None:
    """A retained log must always yield a reading, never an exception.

    The report runs with ``if: always()``, after a gate that may have failed
    part-way through writing a log. A reader that raised on a partial or
    unfamiliar log would replace the gate's own failure with a reporting one,
    so every input must produce a reading.
    """
    profile = parse_scenario_log(text)

    assert profile.measured_seconds >= 0.0, (
        "a reading must never report negative measured time"
    )
    assert profile.unmeasured_seconds is None, (
        "a reading with no process duration must report no overhead"
    )
    assert all(action.action for action in profile.actions), (
        "every action must be named, if only as unavailable"
    )


@given(action_logs())
@settings(max_examples=50)
def test_an_unnamed_log_still_reports_every_task(
    generated: tuple[str, list[float]],
) -> None:
    """Timing evidence must survive the loss of the marker that names its action.

    A log can begin mid-action, or lose the marker lines to retention or
    trimming. The tasks and their durations are still evidence of the run, so
    they must be read into an action reported as unnamed rather than dropped.
    """
    log, durations = generated
    unmarked = "\n".join(
        line for line in log.splitlines() if not line.startswith("INFO")
    )
    profile = parse_scenario_log(unmarked)

    assert [action.action for action in profile.actions] == [ACTION_UNAVAILABLE], (
        "the evidence must be read into one action reported as unnamed"
    )
    assert seconds(task.seconds for task in profile.actions[0].tasks) == durations, (
        "an unnamed action must still carry every duration"
    )
    assert profile.measured_seconds == pytest.approx(
        sum(durations), rel=0, abs=TOLERANCE
    ), "losing the action's name must not lose its measured time"


@given(
    action_logs(),
    st.integers(min_value=0, max_value=20),
    st.booleans(),
)
@settings(max_examples=50)
def test_overhead_is_withheld_rather_than_guessed(
    generated: tuple[str, list[float]], overhead_seconds: int, is_complete: bool
) -> None:
    """Overhead must be reported only when every task was measured.

    Overhead is the scenario's process duration less the time its tasks account
    for: the time Molecule, the collection install and the container runtime
    consumed. When a task went unmeasured, that difference absorbs the missing
    measurement, so the only honest answer is that it is unavailable.
    """
    log, durations = generated
    measured = sum(durations)
    profiled = log if is_complete else interrupted(log)

    profile = parse_scenario_log(profiled, process_seconds=measured + overhead_seconds)

    if not is_complete:
        assert any(task.seconds is None for task in profile.actions[0].tasks), (
            "this log must leave its last task unmeasured"
        )
        assert profile.unmeasured_seconds is None, (
            "an incomplete run must report its overhead as unavailable"
        )
        return
    assert profile.unmeasured_seconds == pytest.approx(
        overhead_seconds, rel=0, abs=TOLERANCE
    ), "a complete run's overhead is its process time less its measured tasks"
