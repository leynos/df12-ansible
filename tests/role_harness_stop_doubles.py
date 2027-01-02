"""A runner double for a run that ended without a failed task."""

from __future__ import annotations

import dataclasses
import io
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _stats() -> dict[str, dict[str, int]]:
    """Return one run's complete statistics, fresh for each runner.

    Returns
    -------
    dict[str, dict[str, int]]
        The three counts the parser reads.
    """
    return {"changed": {}, "ok": {"localhost": 1}, "failures": {}}


@dataclasses.dataclass(slots=True)
class StoppedRunner:
    """Process metadata, events and streams of a run that stopped.

    Parameters
    ----------
    events
        The run's events.
    stats
        The run's statistics.
    output
        Display output the run left.
    errors
        Standard error the run left.
    rc
        Exit status.
    status
        The runner's word for the end.
    """

    events: cabc.Iterable[object]
    stats: object = dataclasses.field(default_factory=_stats)
    output: str = "TASK [First task]\nok: [localhost]\n"
    errors: str = "something broke\n"
    rc: int = -9
    status: str = "failed"

    @property
    def stdout(self) -> io.TextIOWrapper:
        """A fresh handle on the run's output.

        Returns
        -------
        io.TextIOWrapper
            The output, readable as text or bytes.
        """
        return io.TextIOWrapper(io.BytesIO(self.output.encode()), encoding="utf-8")

    @property
    def stderr(self) -> io.TextIOWrapper:
        """A fresh handle on the run's standard error.

        Returns
        -------
        io.TextIOWrapper
            The errors, readable as text or bytes.
        """
        return io.TextIOWrapper(io.BytesIO(self.errors.encode()), encoding="utf-8")


def task_events(
    uuid: str,
    *,
    name: str,
    line: int = 1,
    result: str = "shown",
) -> list[object]:
    """Return one task's start and its result.

    Parameters
    ----------
    uuid
        The task's identifier, which its result carries too.
    name
        The task's rendered name.
    line
        Line of the task in its file.
    result
        ``"shown"`` for an ordinary result, ``"censored"`` for a ``no_log``
        one, ``"none"`` for a run that stopped before any.

    Returns
    -------
    list[object]
        The events in order.
    """
    task = {
        "task": name,
        "task_uuid": uuid,
        "task_action": "ansible.builtin.command",
        "task_path": f"/role/tasks/main.yml:{line}",
    }
    found: list[object] = [{"event": "playbook_on_task_start", "event_data": task}]
    if result != "none":
        res = {"censored": "hidden"} if result == "censored" else {"changed": False}
        found.append({"event": "runner_on_ok", "event_data": {**task, "res": res}})
    return found


def events(
    *, complete: bool = True, result: str = "shown", name: str = "First task"
) -> list[object]:
    """Return one task start, its result, and the statistics when complete.

    Parameters
    ----------
    complete
        Whether the statistics event follows.
    result
        As for :func:`task_events`.
    name
        The task's name.

    Returns
    -------
    list[object]
        The events in order.
    """
    found = task_events("one", name=name, result=result)
    if complete:
        found.append({"event": "playbook_on_stats"})
    return found
