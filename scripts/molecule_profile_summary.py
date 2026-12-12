"""Render the retained scenario timings as the summary a run publishes.

The summary reports three durations and the gap between them, keeping each
one's scope distinct rather than adding any of them together:

measured task time
    What the profile callback clocked inside the playbooks, read from the log
    and summed across the scenarios that produced a task.
scenario process
    What one scenario's whole process took, from the scheduler's telemetry.
    This is the only figure that includes Molecule's own startup, the
    collection install and the container work, so the difference between it
    and the measured task time is the part no task accounts for: the summary
    prints that difference as the scenario's unattributed time.
whole-run
    What the scheduler held the gate for, from its telemetry.

The scenarios run under a bounded worker pool, so their process durations
overlap and their sum is *not* a wall-clock figure and *not* a billed figure;
the summary says exactly that where it prints the sum.

Every figure here is optional, and each missing one is reported as
``unavailable`` rather than as zero or as an omission, because a reader
comparing two runs has to be able to tell a fast run from an unmeasured one.
An action's own elapsed time is read into the profile and carried in the JSON
reading, but the Markdown summary does not print it.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

import collections.abc as cabc
import dataclasses

from molecule_profile_limitations import limitation_notes
from molecule_profile_records import ScenarioReading, TaskRecord

__all__ = [
    "ScenarioReading",
    "overlapping_seconds",
    "render_report",
    "slowest_tasks",
    "unavailable_count",
]

# A figure that was not measured. Spelled the same as the fingerprint's own
# marker so one word means one thing across the run's evidence.
UNAVAILABLE = "unavailable"
# Attached wherever the run duration is printed, so the scheduler's own work
# is not read as task time.
RUN_CAVEAT = (
    "The run duration is what the scheduler held the gate for, including "
    "scenario discovery, admission and cleanup. It is larger than the "
    "scenario work it contains."
)
# How many of the slowest tasks the bounded summary lists. The callback's own
# summary is bounded the same way, so this is a summary of a summary rather
# than a second, quieter truncation.
SLOWEST_TASK_LIMIT = 10
# How many decimal places every printed duration keeps. One is enough for the
# durations this report ranks, and the boundary below is derived from it so the
# two cannot drift apart.
_SECONDS_DECIMALS = 1
_SECONDS_RESOLUTION = 10**-_SECONDS_DECIMALS
# Stated wherever the summed scenario durations are printed. Without it the sum
# reads as a wall-clock figure, which it is not once a worker bound above one
# lets scenarios overlap.
CONCURRENCY_CAVEAT = (
    "Scenario durations overlap under the worker bound, so this total is the "
    "sum of the work the gate scheduled: it is neither wall-clock nor billed "
    "time."
)


def _seconds(value: float | None) -> str:
    """Render *value* in seconds, or :data:`UNAVAILABLE` when unmeasured.

    One decimal place is enough for every duration this report ranks, but not
    for every duration it can be handed. A measured task of 0.027 s would
    round to ``0.0s``, which is the one thing this module exists to keep
    apart: a duration below the printed resolution reads as no duration at
    all. A non-zero value that would round to zero is therefore reported as
    less than the resolution, and a true zero still prints as ``0.0s``.

    Returns
    -------
    str
        The duration with one decimal, ``<0.1s`` for a non-zero duration
        below that resolution, or :data:`UNAVAILABLE`.
    """
    if value is None:
        return UNAVAILABLE
    if 0 < value < _SECONDS_RESOLUTION / 2:
        return f"<{_SECONDS_RESOLUTION:.1f}s"
    return f"{value:.{_SECONDS_DECIMALS}f}s"


def _cell(text: str) -> str:
    """Escape *text* for one cell of a pipe-delimited Markdown table.

    An unescaped ``|`` splits the cell and shifts every later value one column
    left of its header. Task names carry one whenever a name templates a Jinja
    filter, which Ansible then prints as written.

    Returns
    -------
    str
        The text with each ``|`` escaped, so the cell stays one cell.
    """
    return text.replace("|", r"\|")


def _task_seconds(reading: ScenarioReading) -> float | None:
    """Return the scenario's measured task time, when it has any to report.

    The test is whether a duration was read rather than whether a task was
    recorded: see ``ScenarioProfile.has_measured_tasks``, which owns that
    distinction and the reason for it.

    Returns
    -------
    float | None
        The measured task time, or ``None`` when no task was timed.
    """
    profile = reading.profile
    return profile.measured_seconds if profile.has_measured_tasks else None


def _shortfall(reading: ScenarioReading) -> str:
    """Describe what one scenario's evidence is missing, if anything.

    Returns
    -------
    str
        A comma-separated list naming each missing kind of evidence, or ``-``
        when the scenario's evidence is complete.
    """
    missing: list[str] = []
    if reading.outcome is None:
        missing.append("status")
    if reading.process_seconds is None:
        missing.append("process duration")
    if not reading.profile.has_measured_tasks:
        missing.append("task timings")
    if reading.profile.interrupted_actions:
        missing.append("interrupted action")
    if any(action.is_summary_truncated for action in reading.profile.actions):
        missing.append("truncated summary")
    return ", ".join(missing) if missing else "-"


def overlapping_seconds(readings: cabc.Sequence[ScenarioReading]) -> float | None:
    """Return the sum of the scenarios' process durations.

    Returns
    -------
    float | None
        The summed duration, or ``None`` when no scenario recorded one. The
        caller must present this as scheduled work rather than as wall-clock:
        the scenarios run concurrently.
    """
    measured = [
        reading.process_seconds
        for reading in readings
        if reading.process_seconds is not None
    ]
    return sum(measured) if measured else None


def unavailable_count(readings: cabc.Sequence[ScenarioReading]) -> int:
    """Return how many scenarios recorded no process duration.

    Returns
    -------
    int
        The number of scenarios whose process duration went unmeasured.
    """
    return sum(1 for reading in readings if reading.process_seconds is None)


@dataclasses.dataclass(frozen=True, slots=True)
class TaskRow:
    """One task as the slowest-task table reports it.

    Attributes
    ----------
    seconds
        The task's duration. Only measured tasks become rows, because an
        unmeasured one has no duration to rank by and must not be ranked as a
        zero.
    task
        The task record the row was built from.
    target
        The scenario the task ran in.
    action
        The action the task ran in.
    """

    seconds: float
    task: TaskRecord
    target: str
    action: str


def slowest_tasks(
    readings: cabc.Sequence[ScenarioReading], limit: int = SLOWEST_TASK_LIMIT
) -> tuple[TaskRow, ...]:
    """Return the slowest measured tasks across every scenario.

    Repeated task names are kept apart. A scenario may raise the same banner
    in two actions, or twice within one playbook, so a task is identified by
    its scenario, its action and its ordinal position there -- not by its
    name, which two different tasks may share.

    Returns
    -------
    tuple[TaskRow, ...]
        At most *limit* rows, slowest first. Ties keep the order the evidence
        was read in, so two runs over the same logs rank identically.
    """
    rows = [
        TaskRow(
            seconds=task.seconds, task=task, target=reading.target, action=action.action
        )
        for reading in readings
        for action in reading.profile.actions
        for task in action.tasks
        if task.seconds is not None
    ]
    return tuple(sorted(rows, key=lambda row: row.seconds, reverse=True)[:limit])


def _scenario_table(readings: cabc.Sequence[ScenarioReading]) -> list[str]:
    """Render the per-scenario table.

    Returns
    -------
    list[str]
        The table's Markdown lines, a header first and one row per scenario.
    """
    lines = [
        "| Scenario | Outcome | Process | Task time | Unattributed | Missing |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| `{_cell(reading.target)}` | {_cell(reading.outcome or UNAVAILABLE)} "
        f"| {_seconds(reading.process_seconds)} "
        f"| {_seconds(_task_seconds(reading))} "
        f"| {_seconds(reading.profile.unmeasured_seconds)} "
        f"| {_shortfall(reading)} |"
        for reading in readings
    ]
    return lines


def _task_table(rows: cabc.Sequence[TaskRow]) -> list[str]:
    """Render the slowest-task table.

    The scenario, action and position come before the name so that two rows
    sharing a task name are told apart at the left of the row, where a reader
    looks first, rather than by a position column far to the right.

    Returns
    -------
    list[str]
        The table's Markdown lines, a header first and one row per task.
    """
    lines = [
        "| Scenario | Action | Position | Task | Duration | Handler |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| `{_cell(row.target)}` | {_cell(row.action)} | {row.task.ordinal} "
        f"| {_cell(row.task.name)} "
        f"| {row.seconds:.2f}s | {'yes' if row.task.is_handler else 'no'} |"
        for row in rows
    ]
    return lines


def _notes(
    readings: cabc.Sequence[ScenarioReading], run_seconds: float | None
) -> list[str]:
    """Describe what the run's evidence does not establish.

    Returns
    -------
    list[str]
        One sentence per limitation, empty when the evidence is complete.
    """
    notes: list[str] = []
    if run_seconds is None:
        notes.append(
            "The scheduler recorded no run duration, so the gate's own elapsed "
            "time is unmeasured: the run ended before it could report one."
        )
    absent = unavailable_count(readings)
    if absent:
        notes.append(
            f"{absent} of {len(readings)} scenarios have no recorded process "
            "duration, so their share of the gate is unmeasured rather than zero."
        )
    return notes + limitation_notes(readings)


def _duration_bullets(
    readings: cabc.Sequence[ScenarioReading], run_seconds: float | None
) -> list[str]:
    """Return the three duration figures, kept apart and never summed.

    The measured total spans only the scenarios that produced a task, because
    a scenario that timed none contributes no measurement rather than a zero.
    Summing its empty figure anyway would be arithmetically harmless and
    rhetorically wrong: it would present a gate in which nothing was measured
    as a gate whose tasks cost nothing.

    Returns
    -------
    list[str]
        One bullet per figure, each measured independently so no two are ever
        added together.
    """
    measured = [
        seconds
        for reading in readings
        if (seconds := _task_seconds(reading)) is not None
    ]
    return [
        f"- Scenarios: {len(readings)}",
        f"- Run duration: {_seconds(run_seconds)}",
        f"- Scheduled scenario work: {_seconds(overlapping_seconds(readings))}",
        f"- Measured task time: {_seconds(sum(measured) if measured else None)}",
    ]


def render_report(
    readings: cabc.Sequence[ScenarioReading], *, run_seconds: float | None = None
) -> str:
    r"""Render every scenario's timing evidence as one Markdown summary.

    Parameters
    ----------
    readings
        One reading per scenario, in the scheduled target order.
    run_seconds
        How long the scheduler held the gate, when its telemetry recorded it.
        It is reported beside the scenario figures and never in place of them:
        it is the only duration that covers the whole gate, and the only one
        that is neither the sum of the scenarios nor any single scenario's.

    Returns
    -------
    str
        Markdown carrying the three durations, the slowest measured tasks, and
        an explicit statement of what the evidence does not establish.

    Examples
    --------
    >>> from molecule_profile_parser import parse_scenario_log
    >>> log = (
    ...     "INFO     [demo > converge] Executing\n"
    ...     "TASK [Do the thing] ***\n"
    ...     "Monday 12 October 2026  10:46:02 +0200 (0:00:00.004)"
    ...     "       0:00:00.004\n"
    ...     "TASKS RECAP ***\n"
    ...     "Monday 12 October 2026  10:46:02 +0200 (0:00:00.036)"
    ...     "       0:00:00.040\n"
    ...     "Do the thing ---------------------------------------- 0.04s\n"
    ...     "INFO     [demo > converge] Executed: Successful\n"
    ... )
    >>> reading = ScenarioReading(
    ...     target="molecule-scenario-demo-rocky10",
    ...     outcome="success",
    ...     profile=parse_scenario_log(log, process_seconds=30.0),
    ... )
    >>> "| `molecule-scenario-demo-rocky10` | success | 30.0s " in render_report(
    ...     [reading], run_seconds=120.0
    ... )
    True
    >>> "Do the thing" in render_report([reading])
    True
    """
    lines = ["### Molecule scenario timings", ""]
    if not readings:
        message = "No scenario logs were retained, so no task timings are available."
        return "\n".join([*lines, message, ""])
    lines += [CONCURRENCY_CAVEAT, "", RUN_CAVEAT, ""]
    lines += _duration_bullets(readings, run_seconds)
    lines += ["", *_scenario_table(readings), ""]
    rows = slowest_tasks(readings)
    if rows:
        lines += [f"#### Slowest {len(rows)} measured tasks", ""]
        lines += [*_task_table(rows), ""]
    notes = _notes(readings, run_seconds)
    if notes:
        lines += ["#### Limitations", "", *[f"- {note}" for note in notes], ""]
    return "\n".join(lines)
