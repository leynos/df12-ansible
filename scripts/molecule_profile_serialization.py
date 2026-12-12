"""Convert parsed scenario profiles to the retained CI JSON shape."""

import typing as typ

from molecule_profile_records import ScenarioProfile


def profile_reading(profile: ScenarioProfile) -> dict[str, typ.Any]:
    """Return the profile as a JSON-compatible dictionary.

    The shape is the one a consumer reads without re-deriving anything
    from the log: each action names itself and its outcome, and its tasks
    carry their own durations, with ``None`` for a task the callback never
    closed. An unmeasured task is part of the reading rather than an
    omission, because a report that dropped it would leave its action
    looking fully measured.

    Returns
    -------
    dict[str, Any]
        The scenario name, the process duration and every action.
    """
    return {
        "scenario": profile.scenario,
        "process_seconds": profile.process_seconds,
        "measured_seconds": profile.measured_seconds,
        "unmeasured_seconds": profile.unmeasured_seconds,
        "has_task_timings": profile.has_task_timings,
        "has_measured_tasks": profile.has_measured_tasks,
        "actions": [
            {
                "action": action.action,
                "ordinal": action.ordinal,
                "outcome": action.outcome,
                "complete": action.is_complete,
                "truncated": action.is_summary_truncated,
                "summary_rows": action.summary_rows,
                "elapsed_seconds": action.elapsed_seconds,
                "measured_seconds": action.measured_seconds,
                "tasks": [
                    {
                        "name": task.name,
                        "ordinal": task.ordinal,
                        "handler": task.is_handler,
                        "seconds": task.seconds,
                    }
                    for task in action.tasks
                ],
            }
            for action in profile.actions
        ],
    }
