"""The records one parsed scenario log yields.

These are the shapes the CI summary and any later comparison read, so they
carry the distinctions a report must not lose. A task the callback never
closed reports ``None`` rather than zero, so a run that was cut short cannot be
read as a run that was fast. An action whose playbook was interrupted is told
from one that simply ran no playbook. The scenario's whole process duration is
kept beside its measured task time so the difference between them -- the time
Molecule, the collection install and the container runtime consumed -- can be
reported as unattributed rather than mistaken for task time.

:class:`ScenarioReading` sits beside them because it is the same kind of shape
one level up: one scenario's retained evidence, holding the profile a parser
produced beside the outcome and the process duration the scheduler's telemetry
recorded. The reporting modules read it; nothing here reads them.

:class:`ScenarioEvidence` carries the scheduler's measured outcome and process
duration before those values are joined to the task profile.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import dataclasses

__all__ = [
    "ACTION_UNAVAILABLE",
    "SCENARIO_UNAVAILABLE",
    "ActionRecord",
    "ScenarioEvidence",
    "ScenarioProfile",
    "ScenarioReading",
    "TaskRecord",
]

# A scenario or action a log did not name. Both are reported as this rather
# than as an empty string, so a consumer can tell "unknown" from "absent".
ACTION_UNAVAILABLE = "unavailable"
SCENARIO_UNAVAILABLE = "unavailable"


@dataclasses.dataclass(frozen=True, slots=True)
class TaskRecord:
    """One task or handler a profile invocation clocked.

    Attributes
    ----------
    ordinal
        Zero-based position within the invocation. This is what keys a
        repeated task name to the right duration, because a scenario may raise
        the same banner more than once.
    name
        The task name exactly as Ansible printed it.
    is_handler
        Whether Ansible raised the handler banner rather than the task banner.
    seconds
        The task's duration, or ``None`` when the invocation ended before the
        callback could close it. An unmeasured task is never reported as zero.
    """

    ordinal: int
    name: str
    is_handler: bool
    seconds: float | None


@dataclasses.dataclass(frozen=True, slots=True)
class ActionRecord:
    """One action of a scenario's test matrix.

    Attributes
    ----------
    action
        Molecule's action name, such as ``converge`` or ``idempotence``.
    ordinal
        Zero-based position within the scenario, which distinguishes the two
        ``destroy`` actions of a full test sequence.
    outcome
        Molecule's outcome word for the action, or ``None`` when the log ends
        before the action reported one. A run that was interrupted leaves its
        last action without an outcome, which is how an incomplete action is
        told from a successful one.
    tasks
        The action's tasks and handlers, in the order they ran.
    elapsed_seconds
        The cumulative elapsed value on the action's latest callback timestamp
        line, or ``None`` when it printed none. An interrupted action reports
        how far it got, so this is not always a finished action's duration.
    summary_rows
        Number of rows the callback's task summary listed, or ``None`` when
        the callback never printed a summary.
    """

    action: str
    ordinal: int
    outcome: str | None
    tasks: tuple[TaskRecord, ...]
    elapsed_seconds: float | None
    summary_rows: int | None

    @property
    def is_complete(self) -> bool:
        """Whether the callback finished the action's playbook.

        The callback prints its summary from ``v2_playbook_on_stats``, which
        Ansible calls even when a task failed, so a summary means every task
        was closed. Its absence means the playbook was interrupted or the log
        was truncated, and the trailing tasks have no duration to report.
        """
        return self.summary_rows is not None

    @property
    def is_summary_truncated(self) -> bool:
        """Whether the summary listed fewer tasks than the action ran.

        The callback's summary lists only ``output_limit`` tasks (twenty by
        default), so a run with more tasks than that reports a summary that
        does not cover them. The count comes from the rows, not from the
        limit, because the limit is configuration the log does not carry.
        """
        return self.summary_rows is not None and self.summary_rows < len(self.tasks)

    @property
    def measured_seconds(self) -> float:
        """The sum of the action's measured task durations."""
        return sum(task.seconds for task in self.tasks if task.seconds is not None)

    @property
    def unmeasured_tasks(self) -> tuple[TaskRecord, ...]:
        """The action's tasks the callback never closed."""
        return tuple(task for task in self.tasks if task.seconds is None)


@dataclasses.dataclass(frozen=True, slots=True)
class ScenarioProfile:
    """Everything one retained scenario log reports about its timings.

    Attributes
    ----------
    scenario
        Scenario name the log named, or :data:`SCENARIO_UNAVAILABLE`.
    actions
        The scenario's actions, in the order they ran. An action the log never
        named -- because its marker was lost, or because the log begins
        mid-action -- carries :data:`ACTION_UNAVAILABLE` as its name.
    process_seconds
        The scenario's whole process duration, when the scheduler's telemetry
        recorded one.
    """

    scenario: str
    actions: tuple[ActionRecord, ...]
    process_seconds: float | None = None

    @property
    def measured_seconds(self) -> float:
        """The sum of measured task durations across the scenario."""
        return sum(action.measured_seconds for action in self.actions)

    @property
    def interrupted_actions(self) -> tuple[ActionRecord, ...]:
        """The actions that ran a playbook the callback never closed.

        An action that ran no playbook at all -- Molecule's ``dependency``,
        for instance -- is not interrupted: it simply has no task timing to
        contribute. An action whose tasks have no summary is, and its tasks
        are the ones reported as unmeasured.
        """
        return tuple(
            action for action in self.actions if action.tasks and not action.is_complete
        )

    @property
    def has_task_timings(self) -> bool:
        """Whether any action in the scenario produced a task to time.

        Every action Molecule reports without running a playbook -- the
        ``syntax`` check, a missing ``dependency``, a ``destroy`` the run
        skipped -- contributes no tasks and no summary, and that is complete
        evidence: there was nothing to time. So their presence says nothing
        either way, and only a scenario in which *no* action produced a task
        has no task timing at all.

        The distinction matters because such a scenario is otherwise
        indistinguishable from a fully measured one: it has actions, so it is
        not reported as untimed, and none of those actions is interrupted. Its
        measured task time is a sum over nothing, and reporting that as ``0.0s``
        would read as a fast run rather than as an unmeasured one.
        """
        return any(action.tasks for action in self.actions)

    @property
    def has_measured_tasks(self) -> bool:
        """Whether any of the scenario's tasks carries a duration.

        This is the question a report asks before printing a task time, and it
        is not the one :attr:`has_task_timings` answers. A task can be present
        and still carry no duration: the callback writes a duration one line
        *after* the banner it belongs to, so an action cut short before its
        closing timestamp leaves its last task unmeasured, and a duration too
        wide to believe is read as unmeasured rather than converted. A scenario
        of such tasks has task records and no timings, and summing them gives
        ``0.0`` -- which reads as a fast run rather than as an unmeasured one,
        and is the confusion this summary exists to prevent.
        """
        return any(
            task.seconds is not None for action in self.actions for task in action.tasks
        )

    @property
    def unmeasured_seconds(self) -> float | None:
        """The scenario time no task duration accounts for.

        The value is the scenario's process duration less the sum of its
        measured task durations: the time Molecule, the collection install,
        the container runtime and its own bookkeeping consumed. It is
        ``None`` unless the process duration is known, at least one task was
        measured, and no action was interrupted, because a partial sum would
        overstate the overhead and report missing evidence as a measurement.

        Returns
        -------
        float | None
            Unattributed seconds, or ``None`` when they cannot be derived.
        """
        if self.process_seconds is None or self.interrupted_actions:
            return None
        if not self.has_measured_tasks:
            return None
        return max(0.0, self.process_seconds - self.measured_seconds)


@dataclasses.dataclass(frozen=True, slots=True)
class ScenarioEvidence:
    """The scheduler's measured outcome and duration for one scenario.

    Attributes
    ----------
    outcome
        The recorded outcome, or ``None`` when the terminal event omitted it.
    process_seconds
        The whole scenario duration, or ``None`` when it was not measured.
    """

    outcome: str | None
    process_seconds: float | None


@dataclasses.dataclass(frozen=True, slots=True)
class ScenarioReading:
    """One scenario's retained evidence, keyed by the scenario it ran.

    Attributes
    ----------
    target
        The scheduled Make target, which is also the retained log's name.
    outcome
        The outcome the scheduler's telemetry recorded, or ``None`` when the
        run's telemetry is unavailable. The log itself does not carry the
        scenario's status.
    profile
        The timings read out of the retained log.
    """

    target: str
    outcome: str | None
    profile: ScenarioProfile

    @property
    def process_seconds(self) -> float | None:
        """The scenario's whole process duration, when telemetry recorded it."""
        return self.profile.process_seconds
