"""Read Ansible Runner events in the manager refresh tests.

The fixture records each event through the harness's ``runner_run`` hook, in
the order Ansible emits it. These helpers turn that stream into the task names,
failure messages and per-item messages a test asserts on, so ordering and
diagnostics are checked from what Ansible actually ran.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

RESULT_EVENTS = frozenset({"runner_on_ok", "runner_on_skipped", "runner_on_failed"})


def new_events(
    events: cabc.Sequence[dict[str, object]], start: int
) -> list[dict[str, object]]:
    """Return the events a run appended.

    Parameters
    ----------
    events
        Every event the fixture recorded, in emission order.
    start
        The index at which the run began.

    Returns
    -------
    list[dict[str, object]]
        The run's events, in emission order.
    """
    return list(events[start:])


def task_names(events: cabc.Iterable[dict[str, object]]) -> list[str]:
    """Return the result-task names in the order Ansible reported them.

    Parameters
    ----------
    events
        Runner events to inspect.

    Returns
    -------
    list[str]
        One name per task result event.
    """
    names: list[str] = []
    for event in events:
        if event.get("event") not in RESULT_EVENTS:
            continue
        data = typ.cast("dict[str, object]", event.get("event_data", {}))
        name = data.get("task")
        if isinstance(name, str):
            names.append(name)
    return names


def failed_message(events: cabc.Iterable[dict[str, object]], task: str) -> str:
    """Return the message a named task failed with.

    Parameters
    ----------
    events
        Runner events to inspect.
    task
        The task name to look for.

    Returns
    -------
    str
        The failure's ``msg``, or an empty string when the task did not fail.
    """
    for event in events:
        if event.get("event") != "runner_on_failed":
            continue
        data = typ.cast("dict[str, object]", event.get("event_data", {}))
        if data.get("task") != task:
            continue
        result = typ.cast("dict[str, object]", data.get("res", {}))
        message = result.get("msg", "")
        return message if isinstance(message, str) else str(message)
    return ""


def item_failure_message(events: cabc.Iterable[dict[str, object]], task: str) -> str:
    """Return the message a named looping task's failing item reported.

    Parameters
    ----------
    events
        Runner events to inspect.
    task
        The looping task's name.

    Returns
    -------
    str
        The first failing item's ``msg``, or an empty string.
    """
    for event in events:
        if event.get("event") != "runner_item_on_failed":
            continue
        data = typ.cast("dict[str, object]", event.get("event_data", {}))
        if data.get("task") != task:
            continue
        result = typ.cast("dict[str, object]", data.get("res", {}))
        message = result.get("msg", "")
        return message if isinstance(message, str) else str(message)
    return ""


def explain_failure(result: object, events: cabc.Iterable[dict[str, object]]) -> str:
    """Describe a run that should have succeeded.

    The runner's result counts failed tasks without naming them, so each failed
    task and failed item is listed with its message, in emission order.

    Parameters
    ----------
    result
        The harness's result for the run.
    events
        The runner events the run emitted.

    Returns
    -------
    str
        The result, then one ``task: message`` line per failure.

    Examples
    --------
    >>> event = {
    ...     "event": "runner_on_failed",
    ...     "event_data": {"task": "Stop", "res": {"msg": "timed out"}},
    ... }
    >>> print(explain_failure("failed", [event]))
    failed
    Stop: timed out
    """
    lines = [str(result)]
    for event in events:
        if event.get("event") not in {"runner_on_failed", "runner_item_on_failed"}:
            continue
        data = typ.cast("dict[str, object]", event.get("event_data", {}))
        found = typ.cast("dict[str, object]", data.get("res", {}))
        lines.append(f"{data.get('task')}: {found.get('msg', '')}")
    return "\n".join(lines)


def record_event(events: list[dict[str, object]]) -> cabc.Callable[[object], bool]:
    """Return an event handler that appends to *events* in emission order.

    Parameters
    ----------
    events
        The list that receives each event.

    Returns
    -------
    Callable[[object], bool]
        The handler Ansible Runner calls for every event.
    """

    def handler(event: object) -> bool:
        """Record one event and let the runner carry on.

        Returns
        -------
        bool
            ``True`` so the runner keeps handling events.
        """
        if isinstance(event, dict):
            events.append(typ.cast("dict[str, object]", event))
        return True

    return handler
