"""The generated multi-action logs the profile-parser properties read.

A retained log holds every action a scenario ran in one file, and the seams
between them are where a reader can misattribute evidence: a repeated action
name, a play boundary that prints no timestamp line, and an interrupted action
followed by the cleanup that still runs. Each action is drawn from
:func:`~molecule_profile_parser_strategies.action_logs`, so this module adds
only those seams.
"""

from __future__ import annotations

import typing as typ

from hypothesis import strategies as st
from molecule_profile_parser_strategies import (
    ACTION_NAMES,
    PLAY_NAMES,
    action_logs,
    interrupted,
)

__all__ = ["ExpectedAction", "scenario_logs"]


def _with_second_play(log: str) -> str:
    """Return *log* with a second play opening before its last task.

    The callback prints no timestamp line for a play, so a play boundary must
    not move a duration onto a neighbouring task.

    Returns
    -------
    str
        The log with one further play banner.
    """
    lines = log.splitlines()
    last_task = max(
        index for index, line in enumerate(lines) if line.startswith("TASK [")
    )
    lines.insert(last_task, f"PLAY [{PLAY_NAMES[1]}] ***")
    return "\n".join(lines) + "\n"


class ExpectedAction(typ.NamedTuple):
    """What a generated action must read as.

    Attributes
    ----------
    name
        The action's marker name, which later actions may repeat.
    task_names
        The action's task banners, in the order they ran.
    durations
        The duration of each task, or ``None`` for the task an interrupted
        action never closed.
    outcome
        The outcome Molecule reported, or ``None`` when it reported none.
    """

    name: str
    task_names: list[str]
    durations: list[float | None]
    outcome: str | None


def _expected_action(
    name: str, log: str, durations: list[float], *, is_interrupted: bool
) -> ExpectedAction:
    """Return what *log*, a complete action's log, must read as.

    Returns
    -------
    ExpectedAction
        The reading of the action as it ran, or as it was cut short.
    """
    return ExpectedAction(
        name=name,
        task_names=[
            line.split("[", 1)[1].split("]", 1)[0]
            for line in log.splitlines()
            if line.startswith("TASK [")
        ],
        durations=[*durations[:-1], None] if is_interrupted else list(durations),
        outcome=None if is_interrupted else "Successful",
    )


@st.composite
def scenario_logs(draw: st.DrawFn) -> tuple[str, list[ExpectedAction]]:
    """Return one retained log of a scenario that ran several actions.

    Actions may repeat a name, as ``converge`` does when ``idempotence`` runs
    the same playbook again. Each may hold two plays or stop before its summary,
    and a cleanup action always follows, because a scenario interrupted part-way
    still cleans up and that action's evidence must not join the unfinished one.

    Returns
    -------
    tuple[str, list[ExpectedAction]]
        The log, and what each action in it must read as, in order.
    """
    names = draw(st.lists(st.sampled_from(ACTION_NAMES[:2]), min_size=1, max_size=3))
    parts: list[str] = []
    expected: list[ExpectedAction] = []
    for name, is_last in [(name, False) for name in names] + [("cleanup", True)]:
        log, durations = draw(action_logs(action_names=(name,)))
        is_interrupted = not is_last and draw(st.booleans())
        two_plays = _with_second_play(log) if draw(st.booleans()) else log
        parts.append(interrupted(two_plays) if is_interrupted else two_plays)
        expected.append(
            _expected_action(name, log, durations, is_interrupted=is_interrupted)
        )
    return "".join(parts), expected
