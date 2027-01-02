"""Collect what a failed run was doing, without letting the report grow.

Ansible censors the results of ``no_log`` tasks but prints every task's name.
The name is therefore reported as the last task only when a result of that task
shows it is not censored. The tails are Ansible's display output as it stands,
names included.
"""

from __future__ import annotations

import os
import re
import typing as typ

from ansible_runner.exceptions import AnsibleRunnerException

from .run_report import RunDiagnostics

if typ.TYPE_CHECKING:
    import collections.abc as cabc

TAIL_LINES: typ.Final = 30
TAIL_CHARACTERS: typ.Final = 4000
# Far more than the tail needs, even when terminal codes fill much of it.
TAIL_WINDOW_BYTES: typ.Final = 65536
# Longer than any terminal code or character, so a cut through one is dropped.
CODE_SLACK_BYTES: typ.Final = 32
NAME_CHARACTERS: typ.Final = 200
PLACE_CHARACTERS: typ.Final = 300
NAME_WITHHELD: typ.Final = "(name withheld: no result shows the task is not no_log)"
TERMINAL_CODES = re.compile(r"\x1b\[[0-9;]*m")

type _Events = cabc.Sequence[cabc.Mapping[str, object]]


def collect(runner: object, events: _Events) -> RunDiagnostics:
    """Describe a finished run from its status, events and output.

    Parameters
    ----------
    runner
        The runner object; ``rc``, ``status``, ``stdout`` and ``stderr`` are
        read from it.
    events
        The run's events, in order.

    Returns
    -------
    RunDiagnostics
        The bounded description of the run.
    """
    name, place = _last_task(events)
    return RunDiagnostics(
        exit_status=getattr(runner, "rc", None),
        state=str(getattr(runner, "status", "unknown")),
        last_task=name,
        last_task_at=place,
        output_tail=_tail(runner, "stdout"),
        error_tail=_tail(runner, "stderr"),
    )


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


def _last_task(events: _Events) -> tuple[str | None, str | None]:
    """Return the name, if it may be shown, and place of the last task started.

    Returns
    -------
    tuple[str | None, str | None]
        Both ``None`` when no task started.
    """
    for event in reversed(events):
        if event.get("event") != "playbook_on_task_start":
            continue
        task = _data(event)
        results = [
            data["res"]
            for data in map(_data, events)
            if "res" in data and data.get("task_uuid") == task.get("task_uuid")
        ]
        shown = bool(results) and not any(map(_is_censored, results))
        name = str(task.get("task", ""))[:NAME_CHARACTERS]
        place = f"{task.get('task_action')} in {task.get('task_path')}"
        return (name if shown else NAME_WITHHELD), place[-PLACE_CHARACTERS:]
    return None, None


def tail_of(stream: typ.BinaryIO, window: int = TAIL_WINDOW_BYTES) -> str:
    r"""Return the end of a stream, reading no more than the window and slack.

    Parameters
    ----------
    stream
        Seekable stream of UTF-8 bytes.
    window
        Bytes from the end to consider.

    Returns
    -------
    str
        At most ``TAIL_LINES`` lines and ``TAIL_CHARACTERS`` characters,
        without terminal codes.

    Examples
    --------
    >>> import io
    >>> tail_of(io.BytesIO(b"one\ntwo\n"))
    'one\ntwo'
    """
    size = stream.seek(0, os.SEEK_END)
    start = max(0, size - window - CODE_SLACK_BYTES)
    stream.seek(start)
    data = stream.read(window + CODE_SLACK_BYTES)
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    text = TERMINAL_CODES.sub("", text).rstrip()
    if start:
        # The window may open inside a character or a terminal code.
        text = text[CODE_SLACK_BYTES:]
    return "\n".join(text.split("\n")[-TAIL_LINES:])[-TAIL_CHARACTERS:]


def _tail(runner: object, name: str) -> str:
    """Return the end of one of the runner's output streams.

    Returns
    -------
    str
        The bounded tail; empty when the runner kept no such stream.
    """
    try:
        stream = getattr(runner, name, None)
        if stream is None:
            return ""
        with stream:
            return tail_of(stream.buffer)
    except (AnsibleRunnerException, OSError) as error:
        return f"({name} could not be read: {error})"
