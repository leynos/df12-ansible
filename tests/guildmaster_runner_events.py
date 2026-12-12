"""Read ordered Ansible runner events from a guildmaster test run.

A role run reports what it did through runner events. These helpers turn that
stream into the facts a contract test asserts: which task ran, what it reported
and which failure ended the run.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

type RunnerEvent = dict[str, object]


def task_events(
    events: cabc.Iterable[RunnerEvent], kind: str, task: str
) -> list[RunnerEvent]:
    """Select the events of one kind that named one task.

    Parameters
    ----------
    events : collections.abc.Iterable[RunnerEvent]
        Runner events to filter.
    kind : str
        The runner event name, such as ``runner_on_failed``.
    task : str
        The Ansible task name to match.

    Returns
    -------
    list[RunnerEvent]
        Matching events in the order they occurred.
    """
    selected: list[RunnerEvent] = []
    for event in events:
        if event.get("event") != kind:
            continue
        if _event_data(event).get("task") == task:
            selected.append(event)
    return selected


def terminal_failure(events: cabc.Iterable[RunnerEvent]) -> tuple[str, str]:
    """Read the task name and message of the last failed task.

    Parameters
    ----------
    events : collections.abc.Iterable[RunnerEvent]
        Runner events from one run.

    Returns
    -------
    tuple[str, str]
        The terminal task's name and its ``msg``, empty when it has none.

    Raises
    ------
    AssertionError
        If the run recorded no failed task.
    """
    failures = [event for event in events if event.get("event") == "runner_on_failed"]
    if not failures:
        msg = "the run recorded no failed task"
        raise AssertionError(msg)
    last = failures[-1]
    result = _event_data(last).get("res")
    message = result.get("msg", "") if isinstance(result, dict) else ""
    return str(_event_data(last).get("task", "")), str(message)


def task_messages(events: cabc.Iterable[RunnerEvent], task: str) -> list[str]:
    """Read the failure messages a task recorded, in order.

    Parameters
    ----------
    events : collections.abc.Iterable[RunnerEvent]
        Runner events from one run.
    task : str
        The Ansible task name to read.

    Returns
    -------
    list[str]
        Each recorded ``msg`` for that task, in the order it occurred.
    """
    messages: list[str] = []
    for event in events:
        if event.get("event") not in {"runner_on_failed", "runner_retry"}:
            continue
        if _event_data(event).get("task") != task:
            continue
        result = _event_data(event).get("res")
        if isinstance(result, dict):
            messages.append(str(result.get("msg", "")))
    return messages


def event_result(event: RunnerEvent) -> dict[str, object]:
    """Return an event's recorded task result, or an empty mapping.

    Parameters
    ----------
    event : RunnerEvent
        One Ansible runner event.

    Returns
    -------
    dict[str, object]
        The task result the event carries, empty when it carries none.
    """
    result = _event_data(event).get("res")
    return result if isinstance(result, dict) else {}


def _event_data(event: RunnerEvent) -> dict[str, object]:
    """Return an event's ``event_data`` mapping, or an empty one.

    Returns
    -------
    dict[str, object]
        The event's data, empty when the event carries none.
    """
    data = event.get("event_data")
    return data if isinstance(data, dict) else {}
