"""Describe what a set of scenario readings does not establish.

A summary that reports only the figures it managed to measure reads as
complete, so every way a reading fell short is reported beside them. The
distinctions here are the ones a reader comparing two runs needs: an action
that was cut short has tasks whose durations were never closed, a scenario
whose summary the callback truncated covers fewer tasks than it ran, and a
scenario with no timings at all means the callback never reported for it.

None of the three is a zero. A reader who saw one reported as zero could not
tell a fast run from an unmeasured one, which is the whole reason the summary
carries this section.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from molecule_profile_records import ScenarioReading

__all__ = ["SHORTFALL_SENTENCES", "limitation_notes", "shortfalls"]

# The two ways a scenario can produce no task timing at all: it retained no
# action to read, or it read actions that ran no task. They are kept apart
# because they have different causes -- a log the callback never reported in
# against a log whose actions are bookkeeping or whose playbook output was
# lost -- and a reader diagnosing one needs to know which.
NO_ACTIONS = "untimed"
ACTIONS_WITHOUT_TASKS = "taskless"

# What each kind of incomplete evidence costs the reader, keyed by the kind
# ``shortfalls`` collects. Every sentence ends on a colon because the names it
# names follow it, and every one of them says what the reader cannot derive
# rather than only that something is missing.
SHORTFALL_SENTENCES: typ.Final[dict[str, str]] = {
    "interrupted": (
        "These actions were cut short, so their trailing tasks have no duration "
        "and their unattributed time cannot be derived:"
    ),
    "truncated": (
        "The callback's own summary lists fewer tasks than these actions ran, "
        "so it does not cover every task -- which is what its `output_limit` "
        "does on a long playbook:"
    ),
    "untimed": (
        "These scenarios retained a log with no task timings, so the callback "
        "did not report for them:"
    ),
    "taskless": (
        "No action in these scenarios produced a task, so their task time is "
        "unmeasured rather than zero -- either every action was Molecule's own "
        "bookkeeping or the playbook output did not survive:"
    ),
}


def shortfalls(
    readings: cabc.Sequence[ScenarioReading],
) -> dict[str, list[str]]:
    """Return each kind of incomplete evidence, as labelled names.

    The sentences describing each kind live in :data:`SHORTFALL_SENTENCES`, so
    adding a kind means adding its selection here and one entry beside it. The
    interrupted selection uses ``ScenarioProfile.interrupted_actions``, whose
    guard keeps an action that ran no playbook from reading as cut short, and
    the two no-timing selections use ``ScenarioProfile.has_task_timings`` to
    tell a scenario with nothing to time from one whose timings are missing.

    Returns
    -------
    dict[str, list[str]]
        One entry per kind of shortfall, naming the affected scenarios, empty
        when no reading fell short that way.
    """
    label = "{target} ({action})".format
    return {
        "interrupted": [
            label(target=reading.target, action=action.action)
            for reading in readings
            for action in reading.profile.interrupted_actions
        ],
        "truncated": [
            label(target=reading.target, action=action.action)
            for reading in readings
            for action in reading.profile.actions
            if action.is_summary_truncated
        ],
        NO_ACTIONS: [
            reading.target for reading in readings if not reading.profile.actions
        ],
        ACTIONS_WITHOUT_TASKS: [
            reading.target
            for reading in readings
            if reading.profile.actions and not reading.profile.has_task_timings
        ],
    }


def limitation_notes(readings: cabc.Sequence[ScenarioReading]) -> list[str]:
    """Return one sentence per way these readings fell short of complete.

    Returns
    -------
    list[str]
        One sentence per shortfall kind, empty when the evidence is complete.
    """
    return [
        f"{SHORTFALL_SENTENCES[kind]} {', '.join(names)}."
        for kind, names in shortfalls(readings).items()
        if names
    ]
