"""Read a retained Molecule scenario log into bounded task timing evidence.

The scenario scheduler retains one log per scenario target, holding every
action the scenario ran and the task timings ``ansible.posix.profile_tasks``
printed for them. This module turns such a log into the records
:mod:`molecule_profile_records` defines, so the CI summary, and any later
comparison, read one parsed shape instead of re-deriving it from text.

The callback's output has a shape worth stating exactly, because two of its
properties are easy to get wrong.

It prints a task's banner, then a timestamp line naming the *previous* task's
duration and the playbook's cumulative elapsed time, and it prints one more
timestamp line after its ``TASKS RECAP`` banner to close the final task. So
for banners ``B1..Bn`` and timestamp lines ``T1..T(n+1)``, the duration of
``Bi`` is the ``previous`` value of ``T(i+1)``; ``T1``'s value is the time
between the callback being imported and the first task starting, and belongs
to no task. Reading ``T(i+1)`` as ``Bi``'s own start instead would misstate
every task and leave the last one unmeasured.

The summary that follows the final timestamp is sorted by duration, so it
cannot be keyed to a task by position, and it lists only ``output_limit``
tasks (twenty by default). Task order and truncation are therefore read from
the banners and the summary's row count, never from the summary's order.

A log can also lose the lines that carried Molecule's markers, or begin
mid-action. Timing evidence found outside any action is still read: it lands
in an action named :data:`ACTION_UNAVAILABLE`, so a reader finds both the tasks
and the fact that the log did not say which action they belonged to.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import dataclasses
import re
import typing as typ

from molecule_profile_log_lines import LogLine, duration_seconds, read_log_lines
from molecule_profile_records import (
    ACTION_UNAVAILABLE,
    SCENARIO_UNAVAILABLE,
    ActionRecord,
    ScenarioProfile,
    TaskRecord,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "ACTION_UNAVAILABLE",
    "LOG_LEVELS",
    "SCENARIO_UNAVAILABLE",
    "ActionRecord",
    "LogLine",
    "ScenarioProfile",
    "TaskRecord",
    "parse_scenario_log",
    "read_log_lines",
]

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

# The callback's timestamp line. The separator between the two durations is a
# `filled()` run of spaces and stars whose width depends on the display, so it
# is matched loosely; the callback always writes one space before the elapsed
# duration when the two are closer than the padding.
TIMESTAMP_LINE = re.compile(
    r"^(?P<started>\w+ \d{1,2} \w+ \d{4}\s+\d{2}:\d{2}:\d{2} [+-]\d{4})"
    r" \((?P<previous>\d+:\d{2}:\d{2}\.\d{3})\)"
    r"[ *]+(?P<elapsed>\d+:\d{2}:\d{2}\.\d{3})"
)
# Ansible raises a different banner for a handler it is running.
TASK_BANNER = re.compile(r"^(?P<kind>TASK|RUNNING HANDLER) \[(?P<name>[^\]]+)\]")
TASKS_RECAP_BANNER = "TASKS RECAP"
PLAY_RECAP_BANNER = "PLAY RECAP"
# A summary row: a task name, the dashes the callback pads it with, then its
# duration. The dashes are fill rather than a delimiter -- the callback pads the
# name to a fixed width and right-aligns the duration in a fixed field -- so a
# name wider than its field and a duration wide enough to fill its own each
# leave no dashes between them. Both occur in practice, and the longest names
# belong to the slowest tasks, so requiring a dash would drop exactly the rows a
# profile is read for. The callback builds the row to the display width, so a
# narrower display can split it; the border rejoining above puts it back.
RECAP_ROW = re.compile(r"^(?P<name>.*?\S) +-* +(?P<seconds>\d+\.\d{2})s$")
# Molecule reports each action as the scenario, an action marker, then a
# message. A CI run brackets the scenario and joins the two with `>`, the
# developer shape separates them with an arrow, and the end-of-run `DETAILS`
# block uses the bracket form again without a log level.
ACTION_LINE = re.compile(
    r"^(?:(?P<level>" + "|".join(LOG_LEVELS) + r")\s+)?"
    r"(?:\[(?P<bracket_scenario>[^\]>]+) > (?P<bracket_action>[^\]]+)\]"
    r"|(?P<arrow_scenario>\S+) ➜ (?P<arrow_action>[^:]+):)"
    r"\s*(?P<message>.*)$"
)
EXECUTING = "Executing"
EXECUTED = "Executed:"
# Molecule appends this when an action was declared but has nothing to run.
MISSING_SUFFIX = "(Remove from test_sequence to suppress)"


def _outcome(message: str) -> str | None:
    """Return the outcome word Molecule reported in *message*.

    Returns
    -------
    str | None
        The outcome, or ``None`` when the message reported none.
    """
    remainder = message.split(EXECUTED, 1)[-1].strip()
    remainder = remainder.removesuffix(MISSING_SUFFIX).strip()
    # A failure names its cause in parentheses after the outcome word.
    remainder = remainder.split("(", 1)[0].strip()
    return remainder or None


@dataclasses.dataclass(frozen=True, slots=True)
class _Reader:
    """The records one log has yielded so far, and the action they are under.

    Attributes
    ----------
    scenario
        The scenario name the log has named, or :data:`SCENARIO_UNAVAILABLE`.
    actions
        The actions read so far, in the order their markers opened them.
    current
        The action still collecting evidence, or ``None`` between actions.
    """

    scenario: str = SCENARIO_UNAVAILABLE
    actions: tuple[_ActionBuilder, ...] = ()
    current: _ActionBuilder | None = None


@dataclasses.dataclass(slots=True)
class _ActionBuilder:
    """Accumulate one action's lines as they are read."""

    action: str
    ordinal: int
    banners: list[tuple[str, bool]] = dataclasses.field(default_factory=list)
    previous: list[float | None] = dataclasses.field(default_factory=list)
    elapsed_seconds: float | None = None
    summary_rows: int | None = None
    outcome: str | None = None

    def add_banner(self, name: str, *, is_handler: bool) -> None:
        """Record a task banner."""
        self.banners.append((name, is_handler))

    def add_timestamp(self, previous: float | None, elapsed: float | None) -> None:
        """Record one timestamp line's durations.

        An unreadable duration is kept as ``None`` in its own position rather
        than dropped. The list is positional -- a banner's duration is the
        *next* line's ``previous`` value -- so a dropped entry would shift
        every later task's timing onto its predecessor and read as a
        measurement of the wrong task.
        """
        self.previous.append(previous)
        self.elapsed_seconds = elapsed

    def action_record(self) -> ActionRecord:
        """Return the accumulated action.

        Each banner's duration is the ``previous`` value of the timestamp line
        that follows the *next* banner, so the list of durations is the list of
        ``previous`` values shifted by one. A banner with no shifted value is
        the action's last, and is unmeasured because the callback never closed
        it.

        Returns
        -------
        ActionRecord
            The action's tasks, elapsed time and summary row count.
        """
        tasks = tuple(
            TaskRecord(
                ordinal=ordinal,
                name=name,
                is_handler=is_handler,
                seconds=(
                    self.previous[ordinal + 1]
                    if ordinal + 1 < len(self.previous)
                    else None
                ),
            )
            for ordinal, (name, is_handler) in enumerate(self.banners)
        )
        return ActionRecord(
            action=self.action,
            ordinal=self.ordinal,
            outcome=self.outcome,
            tasks=tasks,
            elapsed_seconds=self.elapsed_seconds,
            summary_rows=self.summary_rows,
        )


def _summary_rows(lines: cabc.Sequence[LogLine], start: int) -> int:
    """Return how many task rows the summary beginning at *start* lists.

    The rows are counted rather than read, because the callback's own order is
    by duration: the count says whether its output limit truncated the
    summary, and the names and durations come from the banners and timestamp
    lines instead. A log with no summary, and a summary interrupted before any
    row, both count zero. A row whose dashes the display width consumed still
    counts: losing it would read as the callback having truncated a summary it
    printed in full.

    Returns
    -------
    int
        Number of task rows in the summary.
    """
    rows = 0
    for line in lines[start + 1 :]:
        if PLAY_RECAP_BANNER in line.text or TASKS_RECAP_BANNER in line.text:
            return rows
        if RECAP_ROW.match(line.text):
            rows += 1
    return rows


def _close_action(current: _ActionBuilder, name: str, message: str) -> None:
    """Record that the open action *current* finished, as *name* reported it.

    The marker names the action that has just finished, so an action reporting
    an outcome other than the open one means the log interleaved two scenarios
    and this reading cannot attribute it. Leaving the outcome unset says so,
    which is why the guard here compares the names rather than trusting the
    marker.
    """
    outcome = _outcome(message)
    current.outcome = outcome if current.action == name else None


def _read_marker(line: LogLine, reading: _Reader) -> _Reader | None:
    """Read one of Molecule's action markers into *reading*.

    An action is left open only while it can still collect evidence: the marker
    that reports its outcome closes it here, rather than at the next
    ``Executing`` marker, so a stray line after a run cannot attach itself to
    it.

    Returns
    -------
    _Reader | None
        The records so far, or ``None`` when the line is not an action marker.
    """
    if not (marker := ACTION_LINE.match(line.text)):
        return None
    name = (marker.group("bracket_action") or marker.group("arrow_action")).strip()
    scenario = (
        marker.group("bracket_scenario") or marker.group("arrow_scenario")
    ) or reading.scenario
    message = marker.group("message")
    if message.startswith(EXECUTING):
        builder = _ActionBuilder(action=name, ordinal=len(reading.actions))
        return _Reader(
            scenario=scenario, actions=(*reading.actions, builder), current=builder
        )
    current = reading.current
    if current is not None and EXECUTED in message:
        _close_action(current, name, message)
        current = None
    return _Reader(scenario=scenario, actions=reading.actions, current=current)


def _read_output(
    line: LogLine,
    reading: _Reader,
    *,
    lines: cabc.Sequence[LogLine],
    index: int,
) -> _Reader:
    """Read one line of a playbook's output into *reading*.

    Returns
    -------
    _Reader
        The records so far, including anything this line contributed.
    """
    current = reading.current
    if banner := TASK_BANNER.match(line.text):
        if current is None:
            # Timing evidence can outlive the marker that opened its action:
            # the marker may have been trimmed away, or the log may begin
            # mid-action. Reading it into an unnamed action keeps the
            # measurement and says the action is unknown. A banner starts the
            # action, so a stray timestamp line on its own fabricates nothing.
            current = _ActionBuilder(
                action=ACTION_UNAVAILABLE, ordinal=len(reading.actions)
            )
            reading = dataclasses.replace(reading, actions=(*reading.actions, current))
        current.add_banner(
            banner.group("name"),
            is_handler=banner.group("kind") == "RUNNING HANDLER",
        )
    elif timestamp := TIMESTAMP_LINE.match(line.text):
        if current is not None:
            current.add_timestamp(
                duration_seconds(timestamp.group("previous")),
                duration_seconds(timestamp.group("elapsed")),
            )
    elif TASKS_RECAP_BANNER in line.text and current is not None:
        current.summary_rows = _summary_rows(lines, index)
    return dataclasses.replace(reading, current=current)


def _read_line(
    line: LogLine,
    reading: _Reader,
    *,
    lines: cabc.Sequence[LogLine],
    index: int,
) -> _Reader:
    """Read one line into the records being accumulated.

    Returns
    -------
    _Reader
        The records so far, and the action left open for the lines after this
        one.
    """
    marked = _read_marker(line, reading)
    if marked is not None:
        return marked
    return _read_output(line, reading, lines=lines, index=index)


def parse_scenario_log(
    text: str,
    *,
    process_seconds: float | None = None,
) -> ScenarioProfile:
    r"""Read one retained scenario log into its timing evidence.

    Parameters
    ----------
    text
        The retained log exactly as the scheduler wrote it.
    process_seconds
        The scenario's whole process duration, when the scheduler's telemetry
        recorded one.

    Returns
    -------
    ScenarioProfile
        The scenario's actions and every task the profile callback clocked.

    Examples
    --------
    >>> log = (
    ...     "INFO     [demo > converge] Executing\n"
    ...     "TASK [Do the thing] ***\n"
    ...     "Monday 12 October 2026  10:46:02 +0200 (0:00:00.004)"
    ...     "       0:00:00.004\n"
    ...     "ok: [demo]\n"
    ...     "TASKS RECAP ***\n"
    ...     "Monday 12 October 2026  10:46:02 +0200 (0:00:00.036)"
    ...     "       0:00:00.040\n"
    ...     "Do the thing ---------------------------------------- 0.04s\n"
    ...     "INFO     [demo > converge] Executed: Successful\n"
    ... )
    >>> profile = parse_scenario_log(log)
    >>> profile.scenario
    'demo'
    >>> profile.actions[0].outcome
    'Successful'
    >>> profile.actions[0].tasks[0].seconds
    0.036
    """
    lines = read_log_lines(text)
    reading = _Reader()
    for index, line in enumerate(lines):
        reading = _read_line(line, reading, lines=lines, index=index)
    return ScenarioProfile(
        scenario=reading.scenario,
        actions=tuple(record.action_record() for record in reading.actions),
        process_seconds=process_seconds,
    )
