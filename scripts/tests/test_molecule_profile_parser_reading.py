"""What the task-profile callback's output means, read from a log.

The callback's output has a shape worth pinning exactly, because two of its
properties are easy to read wrongly. Its timestamp line names the *previous*
task's duration, so a reader that took it for the task's own start would
misstate every task and leave the last one unmeasured. Its summary is sorted by
duration and truncated to ``output_limit`` rows, so a reader that keyed a
duration to a task by position would be reading the summary's order, not the
run's.

These examples use small logs written for the purpose, so each names the
property it pins. :mod:`test_molecule_profile_parser_recorded` reads the
recorded transcripts, and :mod:`test_molecule_profile_parser_presentation`
pins how the border, colour and wrapping are handled.
"""

from __future__ import annotations

import pytest
from molecule_profile_cases import COMPLETE_ACTION, NARROW_NAME_ROWS, WIDE_NAME_ROWS
from molecule_profile_cases import log as _log
from molecule_profile_cases import timestamp as _timestamp
from molecule_profile_parser import (
    SCENARIO_UNAVAILABLE,
    parse_scenario_log,
)

# Both captured rows are used, in the order the callback lists them: slowest
# first.
_PACKAGES_ROW, _DEEPSEEK_ROW = WIDE_NAME_ROWS[::-1]


def test_first_task_gets_its_own_duration() -> None:
    """The callback's timestamp line names the previous task, not the next.

    Reading the line a banner introduces as that banner's own duration shifts
    every measurement by one task and leaves the last unmeasured, which is
    exactly the mistake that would make a profile look plausible and wrong.
    """
    action = parse_scenario_log(COMPLETE_ACTION).actions[0]

    assert [task.name for task in action.tasks] == ["First task", "Second task"], (
        "both tasks must be read, in banner order"
    )
    assert [task.seconds for task in action.tasks] == [2.0, 4.0], (
        "each task must carry its own duration, not its neighbour's"
    )
    assert action.elapsed_seconds == pytest.approx(7.0), (
        "the closing timestamp line's elapsed time must be read"
    )


def test_the_summary_is_not_read_positionally() -> None:
    """A summary sorted by duration must not be keyed by row position.

    The callback lists its rows slowest first, so the first row is the slowest
    task rather than the first task. Keying by row position would attribute
    that duration to whichever task ran first.
    """
    action = parse_scenario_log(COMPLETE_ACTION).actions[0]

    assert action.summary_rows == 2, (
        "the summary's rows must be counted even though they are sorted"
    )
    assert [task.name for task in action.tasks] == ["First task", "Second task"], (
        "banner order must survive the summary's order"
    )
    assert action.tasks[0].seconds == pytest.approx(2.0), (
        "the summary's slowest row must not be attributed to the first task"
    )


def test_an_interrupted_run_leaves_its_last_task_unmeasured() -> None:
    """A log cut short must not report the open task as having taken no time.

    The callback closes a task with the timestamp line printed after the next
    banner, so an interrupted run has a trailing task with no duration. Zero
    would read as "this task was free", which the log does not support.
    """
    truncated = _log(*COMPLETE_ACTION.splitlines()[:6])
    action = parse_scenario_log(truncated).actions[0]

    assert not action.is_complete, "a log without the callback's summary is incomplete"
    assert [task.name for task in action.tasks] == ["First task", "Second task"], (
        "both banners must still be read"
    )
    assert action.tasks[0].seconds == pytest.approx(2.0), (
        "the closed task is still measured"
    )
    assert action.tasks[1].seconds is None, (
        "the unclosed task's duration must be absent, never zero"
    )
    assert [task.name for task in action.unmeasured_tasks] == ["Second task"], (
        "the unclosed task must be reported as unmeasured"
    )
    assert action.measured_seconds == pytest.approx(2.0), (
        "a partial sum must count only the measured tasks"
    )


def test_a_row_whose_dashes_the_display_consumed_is_still_counted() -> None:
    """A summary row must count even when the name has eaten its dashes.

    The callback pads a row to the display width and right-aligns the duration
    in a fixed field, so the dashes between the two are fill rather than a
    delimiter. A name wider than the name field leaves one dash, and a duration
    wide enough to fill its own field leaves none at all. Both are printed in
    full by the callback, so a reader that required a run of dashes would
    undercount the summary and then report the callback as having truncated a
    summary it printed complete -- on the longest, slowest tasks.
    """
    log = _log(
        "INFO     [demo > converge] Executing",
        "TASK [Install the baseline packages] ***",
        _timestamp("0:00:01.000", "0:00:01.000"),
        "TASK [Install system packages (RPM)] ***",
        _timestamp("0:00:02.000", "0:00:03.000"),
        ("TASK [Ensure DeepSeek-TUI module Python package installer is available] ***"),
        _timestamp("0:00:04.000", "0:00:05.000"),
        "TASKS RECAP ***",
        _timestamp("0:12:49.380", "0:12:52.381"),
        _DEEPSEEK_ROW,
        _PACKAGES_ROW,
        NARROW_NAME_ROWS[0],
    )
    action = parse_scenario_log(log).actions[0]

    assert action.summary_rows == 3, "a row the name consumed is still a row"
    assert not action.is_summary_truncated, (
        "a summary listing every task must not read as truncated"
    )
    assert [task.name for task in action.tasks] == [
        "Install the baseline packages",
        "Install system packages (RPM)",
        "Ensure DeepSeek-TUI module Python package installer is available",
    ], "both banners must still be read"


def test_a_truncated_summary_is_reported_as_truncated() -> None:
    """A summary listing fewer tasks than ran must say so.

    The callback's ``output_limit`` defaults to twenty, so a long scenario
    reports a summary covering only its slowest tasks. Reading it as complete
    would imply the run had no other tasks.
    """
    thinned = COMPLETE_ACTION.replace(
        "Second task ------------------------------------------ 4.00s\n", ""
    )
    action = parse_scenario_log(thinned).actions[0]

    assert action.is_complete, "the summary banner still closes the run"
    assert action.summary_rows == 1, "the summary must report its own row count"
    assert action.is_summary_truncated, "one row for two tasks is a truncation"


def test_an_interrupted_scenario_has_no_unattributed_time() -> None:
    """Overhead must be withheld when any action is incomplete.

    Unattributed time is the process duration less the measured task time. If
    an action is incomplete, that difference silently absorbs all the work the
    missing measurements would have covered and reports it as overhead.
    """
    complete = parse_scenario_log(COMPLETE_ACTION, process_seconds=100.0)
    truncated = parse_scenario_log(
        _log(*COMPLETE_ACTION.splitlines()[:6]), process_seconds=100.0
    )

    assert complete.unmeasured_seconds == pytest.approx(94.0), (
        "a complete run's overhead is its process time less its tasks"
    )
    assert truncated.unmeasured_seconds is None, (
        "an incomplete run must report its overhead as unavailable"
    )
    assert [action.action for action in truncated.interrupted_actions] == [
        "converge"
    ], "the incomplete action must be named"


def test_an_action_with_no_playbook_is_not_interrupted() -> None:
    """Molecule's bookkeeping actions must not count as incomplete.

    ``dependency`` and ``syntax`` report an outcome without running a scenario
    playbook, so they have no tasks and no summary. Counting that as an
    interruption would withhold the overhead of every real run.
    """
    log = _log(
        "INFO     [demo > dependency] Executing",
        "WARNING  [demo > dependency] Executed: 2 missing",
        *COMPLETE_ACTION.splitlines(),
    )
    profile = parse_scenario_log(log, process_seconds=90.0)
    dependency = profile.actions[0]

    assert dependency.outcome == "2 missing", "the outcome must still be read"
    assert dependency.tasks == (), "a bookkeeping action has no tasks"
    assert not dependency.is_complete, "it never printed a task summary"
    assert not profile.interrupted_actions, (
        "an action with no playbook is not an interrupted one"
    )
    assert profile.unmeasured_seconds == pytest.approx(84.0), (
        "overhead must still be derived when only bookkeeping actions lack a summary"
    )


def test_no_process_time_means_no_overhead() -> None:
    """Overhead is unavailable without the scheduler's own measurement."""
    profile = parse_scenario_log(COMPLETE_ACTION)

    assert profile.process_seconds is None, "no process time was supplied"
    assert profile.unmeasured_seconds is None, (
        "overhead must not be derived from task durations alone"
    )


def test_an_empty_log_reads_as_unavailable() -> None:
    """A log with nothing in it must yield no measurement at all."""
    for empty in ("", "\n", "   \n"):
        profile = parse_scenario_log(empty)

        assert profile.scenario == SCENARIO_UNAVAILABLE, (
            "an unnamed scenario must not read as an empty name"
        )
        assert not profile.actions, "an empty log has no actions"
        assert profile.measured_seconds == pytest.approx(0.0), (
            "nothing measured is zero seconds"
        )
        assert profile.unmeasured_seconds is None, (
            "an empty log must not report zero overhead as a measurement"
        )


def test_handlers_are_told_apart_from_tasks() -> None:
    """A handler must be read, and marked as one.

    Ansible raises a different banner for a handler, and a handler's timing is
    as much a part of a scenario's cost as a task's.
    """
    log = _log(
        "INFO     [demo > converge] Executing",
        "TASK [Notify me] ***",
        _timestamp("0:00:01.000", "0:00:01.000"),
        "RUNNING HANDLER [Restart the thing] ***",
        _timestamp("0:00:02.000", "0:00:03.000"),
        "TASKS RECAP ***",
        _timestamp("0:00:03.000", "0:00:06.000"),
        "Restart the thing -------------------------------- 3.00s",
        "Notify me ---------------------------------------- 2.00s",
    )
    tasks = parse_scenario_log(log).actions[0].tasks

    assert [task.name for task in tasks] == ["Notify me", "Restart the thing"], (
        "the handler must be read where it ran"
    )
    assert [task.is_handler for task in tasks] == [False, True], (
        "only the handler banner marks a handler"
    )


def test_repeated_task_names_keep_their_own_durations() -> None:
    """A name raised twice must keep both occurrences apart by position.

    A scenario that applies the same role in two plays raises the same banners
    twice with different durations, so a reader keyed by name would collapse
    them.
    """
    log = _log(
        "INFO     [demo > converge] Executing",
        "TASK [Render the file] ***",
        _timestamp("0:00:01.000", "0:00:01.000"),
        "TASK [Render the file] ***",
        _timestamp("0:00:02.000", "0:00:03.000"),
        "TASKS RECAP ***",
        _timestamp("0:00:03.000", "0:00:06.000"),
        "Render the file ---------------------------------- 3.00s",
        "Render the file ---------------------------------- 2.00s",
    )
    tasks = parse_scenario_log(log).actions[0].tasks

    assert [task.name for task in tasks] == ["Render the file"] * 2, (
        "both occurrences must be read"
    )
    assert [task.ordinal for task in tasks] == [0, 1], (
        "position must be the key that separates them"
    )
    assert [task.seconds for task in tasks] == [2.0, 3.0], (
        "each occurrence must carry its own duration"
    )


def test_repeated_actions_keep_their_ordinals() -> None:
    """A scenario destroys twice; each destroy must be told apart.

    A full test sequence creates and destroys, then destroys again for
    cleanup, so the action name alone does not identify an action.
    """
    log = _log(
        "INFO     [demo > destroy] Executing",
        "TASK [Tear the first one down] ***",
        _timestamp("0:00:01.000", "0:00:01.000"),
        "TASKS RECAP ***",
        _timestamp("0:00:02.000", "0:00:03.000"),
        "Tear the first one down -------------------------- 2.00s",
        "INFO     [demo > destroy] Executed: Successful",
        "INFO     [demo > destroy] Executing",
        "TASK [Tear the second one down] ***",
        _timestamp("0:00:04.000", "0:00:04.000"),
        "TASKS RECAP ***",
        _timestamp("0:00:05.000", "0:00:09.000"),
        "Tear the second one down ------------------------- 5.00s",
        "INFO     [demo > destroy] Executed: Successful",
    )
    actions = parse_scenario_log(log).actions

    assert [action.action for action in actions] == ["destroy", "destroy"], (
        "both destroys must be read"
    )
    assert [action.ordinal for action in actions] == [0, 1], (
        "the ordinal must tell the two destroys apart"
    )
    assert [action.outcome for action in actions] == ["Successful", "Successful"], (
        "each destroy must carry its own outcome"
    )
    assert [action.measured_seconds for action in actions] == [2.0, 5.0], (
        "each destroy must carry its own task durations"
    )


def test_a_failed_action_reports_its_outcome_without_its_cause() -> None:
    """A failure must be readable as a failure, with its cause separated.

    Molecule writes the outcome and its cause as ``Executed: Failed (Ansible
    return code was 2, ...)``. Reporting the whole tail as the outcome would
    make a failure indistinguishable from a status word.
    """
    log = _log(
        "INFO     [demo > converge] Executing",
        "TASK [Fail the thing] ***",
        _timestamp("0:00:01.000", "0:00:01.000"),
        "fatal: [demo]: FAILED!",
        "TASKS RECAP ***",
        _timestamp("0:00:02.000", "0:00:03.000"),
        "Fail the thing ----------------------------------- 2.00s",
        "ERROR    [demo > converge] Executed: Failed"
        " (Ansible return code was 2, command was: ansible-playbook converge.yml)",
    )
    action = parse_scenario_log(log).actions[0]

    assert action.outcome == "Failed", (
        "the outcome must be read without its parenthesized cause"
    )
    assert action.is_complete, (
        "the callback prints its summary even when a task failed, so a failed "
        "playbook is still a complete measurement"
    )


def test_a_missing_action_reports_the_suppression_hint_separately() -> None:
    """The suppression hint is advice, not part of the outcome.

    Molecule appends ``(Remove from test_sequence to suppress)`` to an action
    it declared but had nothing to run, which is not an outcome word.
    """
    log = _log(
        "INFO     [demo > dependency] Executing",
        "WARNING  [demo > dependency] Executed: 2 missing"
        " (Remove from test_sequence to suppress)",
    )

    assert parse_scenario_log(log).actions[0].outcome == "2 missing", (
        "the outcome must not carry the suppression hint"
    )


def test_durations_are_read_as_seconds() -> None:
    """A duration past a minute or an hour must read as the time it names."""
    log = _log(
        "INFO     [demo > converge] Executing",
        "TASK [A slow task] ***",
        _timestamp("0:00:00.010", "0:00:00.010"),
        "TASK [A long task] ***",
        _timestamp("1:02:03.500", "1:02:03.510"),
        "TASKS RECAP ***",
        _timestamp("0:59:59.999", "2:02:03.509"),
        "A long task ------------------------------------ 3600.00s",
        "A slow task -------------------------------------- 60.00s",
    )
    profile = parse_scenario_log(log)

    assert [task.seconds for task in profile.actions[0].tasks] == [
        pytest.approx(3723.5),
        pytest.approx(3599.999),
    ], "an hours-long duration must not be read as minutes or seconds"
    assert profile.actions[0].elapsed_seconds == pytest.approx(7323.509), (
        "the cumulative elapsed time must be read too"
    )
