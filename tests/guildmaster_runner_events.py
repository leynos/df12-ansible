"""Read ordered Ansible runner events from a guildmaster test run.

A role run reports what it did through runner events. These helpers turn that
stream into the facts a contract test asserts: which task ran, what it reported
and which failure ended the run.
"""

from __future__ import annotations

import typing as typ

from role_harness.runner_streams import run_playbook

if typ.TYPE_CHECKING:
    import collections.abc as cabc

type RunnerEvent = dict[str, object]


def recording_runner(
    events: list[RunnerEvent],
) -> cabc.Callable[..., typ.Any]:
    """Build a ``runner_run`` that keeps each event of the real run.

    Parameters
    ----------
    events : list[RunnerEvent]
        Receives the events in the order they occurred.

    Returns
    -------
    collections.abc.Callable
        A stand-in for ``ansible_runner.interface.run``.
    """

    def record(event: RunnerEvent) -> bool:
        """Append one event.

        Returns
        -------
        bool
            ``True``, so that the runner keeps handling events.
        """
        events.append(event)
        return True

    def run(**arguments: object) -> object:
        """Run the real runner with the recording handler.

        Returns
        -------
        object
            The real runner's result.
        """
        return run_playbook(event_handler=record, **arguments)

    return run


def failure_report(events: cabc.Iterable[RunnerEvent]) -> str:
    """Name every task that failed, rescued ones included, and say why.

    A rescue replaces a module's failure with its own, so the last failure
    alone can hide the cause; a module that crashes leaves it in ``exception``
    or ``module_stderr``.

    Parameters
    ----------
    events : collections.abc.Iterable[RunnerEvent]
        Runner events from one run.

    Returns
    -------
    str
        One entry for each failure, or a statement that there was none. An
        entry starts at the margin, and its further lines, as a traceback has,
        are indented. It opens with the task name, stripped of surrounding
        white space; a blank name counts as none.
    """
    entries = []
    for event in events:
        if event.get("event") not in {"runner_on_failed", "runner_on_unreachable"}:
            continue
        result = event_result(event)
        said = " | ".join(
            str(result[key])
            for key in ("msg", "exception", "module_stderr")
            if result.get(key)
        )
        task = str(_event_data(event).get("task") or "").strip() or "(unnamed task)"
        entry = f"{task}: {said or '(no message)'}"
        entries.append("\n    ".join(entry.splitlines()))
    return "\n".join(entries) or "no task failed"


def run_report(result: object, events: cabc.Iterable[RunnerEvent]) -> str:
    """Say what a run's result and its failed tasks say.

    Use this, not :func:`failure_report` alone, in an assertion message: a run
    can fail with no failed task, and only the result then carries a reason.

    Parameters
    ----------
    result : object
        The role result of the run.
    events : collections.abc.Iterable[RunnerEvent]
        Runner events from the same run.

    Returns
    -------
    str
        The result, then one entry for each failed task.
    """
    return f"{result}\n{failure_report(events)}"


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
