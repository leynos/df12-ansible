"""How a log's border, colour and wrapping are read.

Molecule draws playbook output inside a bordered box and hard-wraps long lines,
but only when it decides to render markup. A CI job retains the plain shape; a
developer sees the boxed, coloured one. The same run therefore reaches a reader
in two different shapes, and a comparison between them is only meaningful if
both read alike.

The escapes are the hazard. Molecule writes its border dim and lets a coloured
payload open its own colour straight after the box glyph, so the escapes sit
*inside* the border rather than only before it -- and a wrapped continuation
repeats the border plainly. These tests pin the rules that read both.
"""

from __future__ import annotations

import re

import pytest
from molecule_profile_cases import (
    BORDER,
    COLOURED_BORDER,
    COLOURED_CONTINUATION,
    COLOURED_PAYLOAD_BORDER,
    COMPLETE_ACTION,
    CONTINUATION,
)
from molecule_profile_cases import boxed as _boxed
from molecule_profile_cases import log as _log
from molecule_profile_cases import timestamp as _timestamp
from molecule_profile_parser import (
    ACTION_UNAVAILABLE,
    parse_scenario_log,
    read_log_lines,
)


def test_a_boxed_log_reads_as_its_plain_twin_does() -> None:
    """A developer's boxed log must read as a CI run's plain log does.

    Molecule borders and wraps playbook output whenever it renders markup,
    which it does when a colour variable is set or stdout is a terminal. The
    retained CI log is plain, because GitHub Actions sets no colour variable
    and pipes stdout, so one reader has to serve both or the two environments
    would disagree about the same run.
    """
    plain = parse_scenario_log(COMPLETE_ACTION)
    boxed = parse_scenario_log(_boxed(COMPLETE_ACTION))

    assert boxed.actions[0].tasks == plain.actions[0].tasks, (
        "the border must not change any task reading"
    )
    assert boxed.actions[0].summary_rows == plain.actions[0].summary_rows, (
        "the border must not change the summary reading"
    )
    assert boxed.scenario == plain.scenario, "the border must not hide the scenario"


def test_a_coloured_border_reads_as_the_plain_border_does() -> None:
    """Colour around the box glyph must not stop the border being recognised.

    Molecule writes the border dim and resets the colour before the space that
    follows, so the escape lands between the box glyph and the padding rather
    than before the line. A reader that only allowed escapes ahead of the glyph
    would take the coloured border for ordinary text: the wrapped lines would
    never be rejoined, and the timestamp lines that carry every duration would
    be missed because the border never left them.
    """
    boxed = _boxed(COMPLETE_ACTION).replace(BORDER, COLOURED_BORDER)
    plain = parse_scenario_log(COMPLETE_ACTION)
    profile = parse_scenario_log(boxed)

    assert profile.actions[0].tasks == plain.actions[0].tasks, (
        "a coloured border must not change a task reading"
    )
    assert profile.actions[0].summary_rows == plain.actions[0].summary_rows, (
        "a coloured border must not change the summary reading"
    )


def test_a_coloured_payload_keeps_its_own_border() -> None:
    """A coloured payload's line must still read as one bordered line.

    Molecule colours the border and opens the payload's colour immediately
    after it, so a coloured line carries escapes on both sides of the box
    glyph. The line's text begins after them, and the prefix its continuation
    repeats is the stripped one, so stripping before the border is recognised
    is what keeps a coloured line and its plain continuation one line.
    """
    broken = "\n".join([
        f"{COLOURED_BORDER}TASK [A task] ***",
        f"{COLOURED_PAYLOAD_BORDER}{_timestamp('0:00:00.234', '0:00:00.234')}",
        f"{COLOURED_PAYLOAD_BORDER}changed: [demo]",
        f"{COLOURED_BORDER}TASK [A wrapped task] ***",
        # The timestamp line is broken after its first duration, so the
        # value the parser must read sits on the continuation alone, which
        # Molecule writes with a plain border of its own.
        f"{COLOURED_PAYLOAD_BORDER}{_timestamp('0:00:01.234', '')}",
        f"{COLOURED_CONTINUATION}0:00:01.744",
        f"{COLOURED_BORDER}TASKS RECAP ***",
    ])
    lines = read_log_lines(broken)
    action = parse_scenario_log(
        _log("INFO     [demo > converge] Executing", broken)
    ).actions[0]

    assert not any("\x1b" in line.text for line in lines), (
        "no control sequence may survive into a line's text"
    )
    assert any(line.text.endswith("(0:00:01.234) 0:00:01.744") for line in lines), (
        "a continuation of a coloured payload's line must be rejoined"
    )
    assert action.elapsed_seconds == pytest.approx(1.744), (
        "a wrapped elapsed time must be read out of a coloured line"
    )


def test_a_wrapped_line_is_rejoined() -> None:
    """A wrapped duration must be put back together before it is read.

    The callback pads its timestamp line to the width Ansible reports, so with
    Molecule's four-column border prefix the line exceeds an eighty-column
    terminal and is broken at a space. Read line by line, the broken line still
    names one duration -- the task's -- and loses the playbook's elapsed time.
    """
    wrapped = (
        f"{BORDER}Monday 12 October 2026  10:46:02 +0200 (0:00:01.234)\n"
        f"{CONTINUATION}0:00:01.744"
    )
    log = _log(
        "INFO     [demo > converge] Executing",
        f"{BORDER}TASK [First task] ***",
        f"{BORDER}{_timestamp('0:00:00.010', '0:00:00.010')}",
        f"{BORDER}TASK [Second task] ***",
        f"{BORDER}{_timestamp('0:00:00.500', '0:00:00.510')}",
        f"{BORDER}TASKS RECAP ***",
        wrapped,
        f"{BORDER}Second task -------------------------------------- 1.23s",
    )
    lines = read_log_lines(wrapped)
    action = parse_scenario_log(log).actions[0]

    assert len(lines) == 1, "the continuation must be rejoined to its line"
    assert lines[0].text.endswith("(0:00:01.234) 0:00:01.744"), (
        "the rejoined line must carry both durations"
    )
    assert [task.seconds for task in action.tasks] == [
        pytest.approx(0.5),
        pytest.approx(1.234),
    ], "a wrapped duration must be rejoined before it is parsed"
    assert action.elapsed_seconds == pytest.approx(1.744), (
        "the elapsed time left on the continuation must be read"
    )


def test_the_plain_shape_is_not_reflowed() -> None:
    """A plain log must pass through the reader unchanged.

    Rejoining is a consequence of the border. A plain line is a whole line, so
    guessing that one continues another would corrupt the very shape a CI run
    retains.
    """
    plain = _log(
        "TASK [A task] ***",
        "     a plain indented line that follows a task banner",
        "PLAY [Demo] ***",
    )
    lines = read_log_lines(plain)

    assert len(lines) == 3, "no plain line may be rejoined"
    assert lines[1].text == "     a plain indented line that follows a task banner", (
        "a plain line's text must be preserved exactly"
    )


def test_a_blank_bordered_line_is_not_a_continuation() -> None:
    """A blank bordered line separates rather than continues.

    Molecule writes its border for every line of a command's output, including
    its blank ones, and gives a wrapped continuation two further spaces.
    Treating a blank bordered line as a continuation would join two unrelated
    lines.
    """
    lines = read_log_lines(
        _log(f"{BORDER}TASK [A task] ***", BORDER, f"{BORDER}changed: [demo]")
    )

    assert [line.text for line in lines] == [
        "TASK [A task] ***",
        "",
        "changed: [demo]",
    ], "a blank bordered line must stay its own line"


def test_colour_is_removed_before_anything_is_read() -> None:
    """A coloured log must read as its plain equivalent does.

    Molecule and Ansible both colour their output, and a log is retained with
    whichever colour it was written with, so colour must not reach a reading.
    """
    coloured = COMPLETE_ACTION.replace(
        "TASK [First task]", "\x1b[1mTASK [First task]\x1b[0m"
    ).replace("Executed: Successful", "\x1b[32mExecuted: Successful\x1b[0m")
    profile = parse_scenario_log(coloured)
    plain = parse_scenario_log(COMPLETE_ACTION)

    assert profile.actions[0].tasks == plain.actions[0].tasks, (
        "colour must not change a task reading"
    )
    assert profile.actions[0].outcome == "Successful", (
        "colour must not reach the outcome"
    )


ACTION_MARKER = re.compile(r"^(?:DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+")


def test_a_log_without_action_markers_still_reports_its_tasks() -> None:
    """A transcript of the profile callback alone must still read.

    A retained log is written by Molecule, but the reading must not depend on
    Molecule's markers being present: a captured playbook transcript is still
    evidence of the timings when the wrapper around it is missing.
    """
    transcript = _log(
        *(
            line
            for line in COMPLETE_ACTION.splitlines()
            if not ACTION_MARKER.match(line)
        )
    )
    profile = parse_scenario_log(transcript)

    assert len(profile.actions) == 1, "one unnamed action must hold the timing evidence"
    assert profile.actions[0].action == ACTION_UNAVAILABLE, (
        "an action the log did not name must be reported as unnamed"
    )
    assert [task.name for task in profile.actions[0].tasks] == [
        "First task",
        "Second task",
    ], "the tasks must be read even without an action to belong to"
    assert profile.actions[0].is_complete, (
        "the callback's summary still closes the unnamed action"
    )


@pytest.mark.parametrize(
    "separator",
    [" ", "        ", " ********", " " * 60],
    ids=["single", "run", "stars", "wide"],
)
def test_the_gap_between_the_durations_is_not_fixed(separator: str) -> None:
    """The separator before the elapsed time varies with the display width.

    The callback pads its timestamp line to the width Ansible reports, so the
    run of spaces between the two durations is not fixed. Matching it exactly
    would make the reading depend on the terminal the run happened to use.
    """
    log = _log(
        "INFO     [demo > converge] Executing",
        "TASK [A task] ***",
        f"Monday 12 October 2026  10:46:02 +0200 (0:00:01.234){separator}0:00:01.744",
        "TASKS RECAP ***",
        f"Monday 12 October 2026  10:46:04 +0200 (0:00:01.234){separator}0:00:02.978",
        "A task ------------------------------------------- 1.23s",
    )

    assert parse_scenario_log(log).actions[0].elapsed_seconds == pytest.approx(2.978), (
        f"a separator of {separator!r} must still be read"
    )
