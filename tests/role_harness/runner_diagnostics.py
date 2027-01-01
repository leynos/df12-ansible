"""Collect what a failed run was doing, without letting the report grow.

Only Ansible's own display output is read. Ansible has already censored the
results of ``no_log`` tasks there; task results and arguments are not taken
from the events.
"""

from __future__ import annotations

import collections
import re
import typing as typ

from ansible_runner.exceptions import AnsibleRunnerException

from .runner_models import RunDiagnostics

if typ.TYPE_CHECKING:
    import collections.abc as cabc

TAIL_LINES: typ.Final = 30
TAIL_CHARACTERS: typ.Final = 4000
NAME_CHARACTERS: typ.Final = 200
TERMINAL_CODES = re.compile(r"\x1b\[[0-9;]*m")


def collect(
    runner: object, events: cabc.Sequence[cabc.Mapping[str, object]]
) -> RunDiagnostics:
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
    return RunDiagnostics(
        exit_status=getattr(runner, "rc", None),
        state=str(getattr(runner, "status", "unknown")),
        last_task=_last_task(events),
        output_tail=_tail(runner, "stdout"),
        error_tail=_tail(runner, "stderr"),
    )


def _last_task(events: cabc.Sequence[cabc.Mapping[str, object]]) -> str | None:
    """Return the name of the last task Ansible started.

    Returns
    -------
    str | None
        The name, or ``None`` when no task started.
    """
    for event in reversed(events):
        data = event.get("event_data")
        if event.get("event") == "playbook_on_task_start" and isinstance(data, dict):
            return str(data.get("task", ""))[:NAME_CHARACTERS]
    return None


def _tail(runner: object, name: str) -> str:
    """Return the end of one of the runner's output streams.

    Returns
    -------
    str
        At most ``TAIL_LINES`` lines and ``TAIL_CHARACTERS`` characters; empty
        when the runner kept no such stream.
    """
    try:
        stream = getattr(runner, name, None)
        if stream is None:
            return ""
        with stream:
            lines = collections.deque(stream, maxlen=TAIL_LINES)
    except (AnsibleRunnerException, OSError) as error:
        return f"({name} could not be read: {error})"
    text = TERMINAL_CODES.sub("", "".join(lines)).rstrip()
    return text[-TAIL_CHARACTERS:]
