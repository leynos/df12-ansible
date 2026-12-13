"""Describe and render bounded structured telemetry for scenario scheduling.

Every event carries fixed names and bounded values only. Log paths, temporary
paths, command arguments, environment values, log contents, and unbounded
exception text never reach the stream, so the records can be collected from a
shared build host without leaking that host's filesystem layout.

Two correlation fields say how the records of a run belong together. Every event
of one run carries that run's bounded identity as its trace, so interleaved runs
on a shared host can still be told apart, and a process event names the
operation that owns it as its parent, so a cleanup is not left to be matched to
its scenario by an ordinal alone.
"""

import collections.abc as cabc
import dataclasses
import enum
import json
import typing as typ

from molecule_scenario_policy import bounded_identifier


class Event(enum.StrEnum):
    """Fixed lifecycle points a telemetry record can report."""

    START = "start"
    FINISH = "finish"


class Operation(enum.StrEnum):
    """Fixed operations that own a telemetry record."""

    RUN = "scheduler.run"
    SCENARIO = "scenario.process"
    CLEANUP = "cleanup.process"
    INTERRUPT = "scheduler.interrupt"


class Outcome(enum.StrEnum):
    """Fixed outcomes a lifecycle point can report."""

    START = "start"
    SUCCESS = "success"
    FAILURE = "failure"
    CANCEL = "cancel"
    CLEANUP_FAILURE = "cleanup-failure"
    SKIP = "skipped"
    TIMEOUT = "timeout"
    RECEIVED = "received"
    FORWARDED = "forwarded"
    ESCALATED = "escalated"


# Display statuses are the operator-facing vocabulary; telemetry outcomes are
# the fixed machine vocabulary. An unknown status is reported as a failure so a
# new status can never be mistaken for success in the event stream.
_STATUS_OUTCOMES = {
    "PASS": Outcome.SUCCESS,
    "FAIL": Outcome.FAILURE,
    "CANCEL": Outcome.CANCEL,
    "SKIP": Outcome.SKIP,
    "CLEANUP-FAIL": Outcome.CLEANUP_FAILURE,
}

_COUNT_FIELDS = (
    "ordinal",
    "exit_status",
    "elapsed_ms",
    "worker_limit",
    "queue_depth",
    "active_high_water",
)

_FIXED_FIELD_ERROR = "{field} must be one of {allowed!r}, not {value!r}"
_BOUNDED_FIELD_ERROR = (
    "the {field} field must be a bounded identifier, not a path or unbounded text: "
    "{value!r}"
)
_NEGATIVE_FIELD_ERROR = "the {field} field must not be negative: {value!r}"
_SIGNAL_FIELD_ERROR = "the signal field must be a positive number, not {value!r}"


def status_outcome(status: str) -> Outcome:
    """Map an operator-facing display status onto a fixed telemetry outcome.

    Parameters
    ----------
    status:
        Status recorded for one scenario, such as ``PASS`` or ``CLEANUP-FAIL``.

    Returns
    -------
    Outcome
        Fixed telemetry outcome, defaulting to :attr:`Outcome.FAILURE` for
        unknown statuses.

    Examples
    --------
    >>> status_outcome("CLEANUP-FAIL").value
    'cleanup-failure'
    """
    return _STATUS_OUTCOMES.get(status, Outcome.FAILURE)


def return_code_fields(returncode: int | None) -> tuple[int | None, int | None]:
    """Split a child return code into an exit status and a terminating signal.

    Parameters
    ----------
    returncode:
        Child status as reported by the operating system, where a negative
        value means the child was killed by that signal.

    Returns
    -------
    tuple[int | None, int | None]
        Exit status and signal number; exactly one is set when *returncode* is
        not ``None``.

    Examples
    --------
    >>> return_code_fields(-15)
    (None, 15)
    >>> return_code_fields(7)
    (7, None)
    """
    if returncode is None:
        return (None, None)
    if returncode < 0:
        return (None, abs(returncode))
    return (returncode, None)


def _validate_fixed(field: str, value: str, allowed: type[enum.StrEnum]) -> None:
    """Reject a value outside the fixed vocabulary for *field*.

    Raises
    ------
    ValueError
        If *value* is not one of *allowed*.
    """
    allowed_values = sorted(member.value for member in allowed)
    if value not in allowed_values:
        message = _FIXED_FIELD_ERROR.format(
            field=field, allowed=allowed_values, value=str(value)
        )
        raise ValueError(message)


def _validate_bounded(field: str, value: str) -> None:
    """Reject an unbounded or unsafe label for *field*.

    Raises
    ------
    ValueError
        If *value* is not already a bounded identifier.
    """
    if bounded_identifier(value) != value:
        message = _BOUNDED_FIELD_ERROR.format(field=field, value=value)
        raise ValueError(message)


def _validate_count(field: str, value: int | None) -> None:
    """Reject a negative count for *field*.

    Raises
    ------
    ValueError
        If *value* is negative.
    """
    if value is not None and value < 0:
        message = _NEGATIVE_FIELD_ERROR.format(field=field, value=value)
        raise ValueError(message)


@dataclasses.dataclass(frozen=True, slots=True)
class TelemetryEvent:
    """One bounded telemetry record for the scenario scheduler.

    Parameters
    ----------
    event:
        Fixed lifecycle point, one of the :class:`Event` members.
    operation:
        Fixed operation name, one of the :class:`Operation` members.
    outcome:
        Fixed outcome name, one of the :class:`Outcome` members.
    scenario:
        Bounded scenario identity. Raw targets are bounded before they reach
        the event, so a path or an unbounded name is rejected.
    ordinal:
        Zero-based scenario position within the run.
    exit_status:
        Positive child exit status, when the child exited on its own.
    signal:
        Terminating signal number, when the child was killed by a signal.
    elapsed_ms:
        Wall-clock duration in whole milliseconds.
    worker_limit:
        Configured maximum number of concurrent scenario processes.
    queue_depth:
        Targets not yet admitted: every target on a run's start event, and the
        targets the run never admitted on its finish event.
    active_high_water:
        Most scenario processes active at once during the run, reported on its
        finish event so a run that never filled its worker limit can be told
        from one that saturated it.
    trace:
        Bounded identity of the run this event belongs to. Every event of one
        run carries the same trace, so a collector can group its records and
        keep two interleaved runs apart.
    parent:
        Bounded identity of the operation that owns this one, when an event
        belongs to work another operation requested. A cleanup reports the
        scenario it tears down here, so the link to the parent is carried by
        the record rather than inferred from a shared ordinal.

    Raises
    ------
    ValueError
        If a field leaves the fixed, bounded schema.
    """

    event: Event
    operation: Operation
    outcome: Outcome
    scenario: str | None = None
    ordinal: int | None = None
    exit_status: int | None = None
    signal: int | None = None
    elapsed_ms: int | None = None
    worker_limit: int | None = None
    queue_depth: int | None = None
    active_high_water: int | None = None
    trace: str | None = None
    parent: str | None = None

    def __post_init__(self) -> None:
        """Reject any field that leaves the fixed, bounded schema.

        Raises
        ------
        ValueError
            If a field leaves the fixed, bounded schema.
        """
        _validate_fixed("event", self.event, Event)
        _validate_fixed("operation", self.operation, Operation)
        _validate_fixed("outcome", self.outcome, Outcome)
        for field in ("scenario", "trace", "parent"):
            value = getattr(self, field)
            if value is not None:
                _validate_bounded(field, value)
        for field in _COUNT_FIELDS:
            _validate_count(field, getattr(self, field))
        if self.signal is not None and self.signal < 1:
            message = _SIGNAL_FIELD_ERROR.format(value=self.signal)
            raise ValueError(message)

    def payload(self) -> dict[str, object]:
        """Return the bounded fields as a JSON-serialisable mapping.

        Returns
        -------
        dict[str, object]
            Fixed-name fields carrying plain strings; unset optional fields
            are omitted.

        Examples
        --------
        >>> TelemetryEvent(
        ...     event=Event.START,
        ...     operation=Operation.RUN,
        ...     outcome=Outcome.START,
        ...     worker_limit=3,
        ... ).payload() == {
        ...     "event": "start",
        ...     "operation": "scheduler.run",
        ...     "outcome": "start",
        ...     "worker_limit": 3,
        ... }
        True
        """
        fields = dataclasses.asdict(self)
        return {
            name: value.value if isinstance(value, enum.StrEnum) else value
            for name, value in fields.items()
            if value is not None
        }

    def render(self) -> str:
        """Return the event as one JSON object with sorted keys.

        Returns
        -------
        str
            Single-line JSON rendering of :meth:`payload`.
        """
        return json.dumps(self.payload(), sort_keys=True)


class Telemetry(typ.Protocol):
    """Collect emitted telemetry events."""

    def emit(self, event: TelemetryEvent) -> None:
        """Record one telemetry event."""


@dataclasses.dataclass(frozen=True, slots=True)
class JsonLineTelemetry:
    """Render each telemetry event as one JSON line on an injected sink.

    Parameters
    ----------
    sink:
        Destination for a single rendered line, without its newline.

    Examples
    --------
    >>> lines: list[str] = []
    >>> telemetry = JsonLineTelemetry(lines.append)
    >>> telemetry.emit(
    ...     TelemetryEvent(
    ...         event=Event.START,
    ...         operation=Operation.RUN,
    ...         outcome=Outcome.START,
    ...         worker_limit=1,
    ...     )
    ... )
    >>> json.loads(lines[0]) == {
    ...     "event": "start",
    ...     "operation": "scheduler.run",
    ...     "outcome": "start",
    ...     "worker_limit": 1,
    ... }
    True
    """

    sink: cabc.Callable[[str], None]

    def emit(self, event: TelemetryEvent) -> None:
        """Render *event* and hand the line to the sink."""
        self.sink(event.render())


@dataclasses.dataclass(frozen=True, slots=True)
class RunCorrelatedTelemetry:
    """Stamp one run's bounded identity onto every event the run emits.

    Correlating records is a property of the run rather than of each emission
    site: a scenario process, a cleanup process, and an interrupt all belong to
    the same run, and stamping them here means no caller can emit an
    uncorrelated record by forgetting to pass the identity along.

    Parameters
    ----------
    telemetry:
        Collector that receives the correlated events.
    trace:
        Bounded run identity shared by every event of one run.

    Examples
    --------
    >>> lines: list[str] = []
    >>> telemetry = RunCorrelatedTelemetry(
    ...     JsonLineTelemetry(lines.append), "agent-one-101"
    ... )
    >>> telemetry.emit(
    ...     TelemetryEvent(
    ...         event=Event.START,
    ...         operation=Operation.RUN,
    ...         outcome=Outcome.START,
    ...         worker_limit=1,
    ...     )
    ... )
    >>> json.loads(lines[0]) == {
    ...     "event": "start",
    ...     "operation": "scheduler.run",
    ...     "outcome": "start",
    ...     "worker_limit": 1,
    ...     "trace": "agent-one-101",
    ... }
    True
    """

    telemetry: Telemetry
    trace: str

    def emit(self, event: TelemetryEvent) -> None:
        """Emit *event* carrying this run's trace identity."""
        self.telemetry.emit(dataclasses.replace(event, trace=self.trace))
