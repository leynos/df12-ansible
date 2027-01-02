"""Describe what a failed run was doing, from plain values alone.

Ansible censors the results of ``no_log`` tasks but prints every task's name.
A name is therefore shown only when a result of that task shows it is not
censored. Otherwise it is withheld, both as the last task and wherever the
rendered name appears in the tails. Nothing here reads a stream:
``runner_streams`` does that.
"""

from __future__ import annotations

import re
import typing as typ

from .run_report import RunDiagnostics, RunWindows, StreamUnreadable, StreamWindow

if typ.TYPE_CHECKING:
    import collections.abc as cabc

TAIL_LINES: typ.Final = 30
TAIL_CHARACTERS: typ.Final = 4000
# Longer than any terminal code or character, so a cut through one is dropped.
CODE_SLACK: typ.Final = 32
NAME_CHARACTERS: typ.Final = 200
PLACE_CHARACTERS: typ.Final = 300
NAME_WITHHELD: typ.Final = "(name withheld: no result shows the task is not no_log)"
TERMINAL_CODES = re.compile(r"\x1b\[[0-9;]*m")
TASK_STARTS: typ.Final = (
    "playbook_on_task_start",
    "playbook_on_handler_task_start",
)

type _Events = cabc.Sequence[cabc.Mapping[str, object]]


def describe(
    exit_status: int | None, state: str, events: _Events, windows: RunWindows
) -> RunDiagnostics:
    """Describe a finished run from its status, events and output.

    Parameters
    ----------
    exit_status
        Exit status of the Ansible process.
    state
        The runner's word for how the run ended.
    events
        The run's events, in order.
    windows
        The end of each output stream.

    Returns
    -------
    RunDiagnostics
        The bounded description of the run.
    """
    starts = [_data(event) for event in events if event.get("event") in TASK_STARTS]
    shown = _tasks_with_a_loggable_result(events)
    hidden = _names_to_withhold(starts, shown)
    name, place = None, None
    if starts:
        last = starts[-1]
        name = NAME_WITHHELD
        if last.get("task_uuid") in shown:
            name = str(last.get("task", ""))[:NAME_CHARACTERS]
        place = _place(last)
    return RunDiagnostics(
        exit_status=exit_status,
        state=state,
        last_task=name,
        last_task_at=place,
        output_tail=_stream_tail(windows.output, hidden),
        error_tail=_stream_tail(windows.errors, hidden),
    )


def tail_of(window: StreamWindow, hidden: cabc.Sequence[str] = ()) -> str:
    r"""Return the bounded end of a window of one stream.

    Parameters
    ----------
    window
        The end of the stream.
    hidden
        Task names to replace wherever they appear.

    Returns
    -------
    str
        At most ``TAIL_LINES`` lines and ``TAIL_CHARACTERS`` characters,
        without terminal codes and hidden names.

    Examples
    --------
    >>> tail_of(StreamWindow("TASK [secret]\nok\n"), ["secret"]).split("\n")[1]
    'ok'
    """
    text = window.text.replace("\r\n", "\n")
    if window.cut:
        text = _drop_the_cut_edge(text)
    text = TERMINAL_CODES.sub("", text).rstrip()
    # Longest first, so that one name inside another leaves nothing behind.
    # Replaced before the bound, which could otherwise leave part of a name.
    for name in sorted(hidden, key=len, reverse=True):
        text = text.replace(name, NAME_WITHHELD)
    return "\n".join(text.split("\n")[-TAIL_LINES:])[-TAIL_CHARACTERS:]


def _drop_the_cut_edge(text: str) -> str:
    """Drop what a cut may have broken, before any terminal code is removed.

    The slack goes first, with the rest of any code it ends inside, and then
    the rest of the line, so that no part of a name is left.

    Returns
    -------
    str
        The text from there; a single long line keeps all after the slack.
    """
    edge = CODE_SLACK
    for code in TERMINAL_CODES.finditer(text):
        if code.start() >= edge:
            break
        edge = max(edge, code.end())
    rest = text[edge:]
    _, newline, whole_lines = rest.partition("\n")
    return whole_lines if newline and whole_lines.strip() else rest


def _stream_tail(
    window: StreamWindow | StreamUnreadable, hidden: cabc.Sequence[str]
) -> str | StreamUnreadable:
    """Return the tail of a stream that was read, or why it was not.

    Returns
    -------
    str | StreamUnreadable
        The bounded text, or the read's own account.
    """
    if isinstance(window, StreamUnreadable):
        return window
    return tail_of(window, hidden)


def _data(event: cabc.Mapping[str, object]) -> cabc.Mapping[str, object]:
    """Return the event's data, or nothing when it has none.

    Returns
    -------
    cabc.Mapping[str, object]
        The mapping.
    """
    data = event.get("event_data")
    return typ.cast("dict[str, object]", data) if isinstance(data, dict) else {}


def _is_censored(result: object) -> bool:
    """Return whether Ansible hid this result.

    Returns
    -------
    bool
        True for the result of a ``no_log`` task.
    """
    return isinstance(result, dict) and bool(
        "censored" in result or result.get("_ansible_no_log")
    )


def _tasks_with_a_loggable_result(events: _Events) -> frozenset[object]:
    """Return the tasks that have results, none of them censored.

    Returns
    -------
    frozenset[object]
        Their task identifiers.
    """
    reported: set[object] = set()
    censored: set[object] = set()
    for data in map(_data, events):
        if "res" not in data:
            continue
        reported.add(data.get("task_uuid"))
        if _is_censored(data["res"]):
            censored.add(data.get("task_uuid"))
    return frozenset(reported - censored)


def _names_to_withhold(
    starts: cabc.Sequence[cabc.Mapping[str, object]], shown: frozenset[object]
) -> tuple[str, ...]:
    """Return the names of the started tasks that may not be shown.

    An unnamed task is called after its action, which carries no secret and is
    an ordinary word of the output, so it is left alone.

    Returns
    -------
    tuple[str, ...]
        The rendered names.
    """
    return tuple(
        name
        for task in starts
        if task.get("task_uuid") not in shown
        and (name := str(task.get("task", "")))
        and name != task.get("task_action")
    )


def _place(task: cabc.Mapping[str, object]) -> str:
    """Return the task's action, file and line.

    Returns
    -------
    str
        The end of it, within the bound.
    """
    place = f"{task.get('task_action')} in {task.get('task_path')}"
    return place[-PLACE_CHARACTERS:]
