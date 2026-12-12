"""Declare the bounded installer event contract.

Four event types -- ``LogEvent``, ``TelemetryEvent``, ``SpanEvent`` and the
``LogMetrics`` value they share -- each carry a closed set of labels, so a
stage name that no longer exists is refused where it is written rather than
discovered later in a log file.

The labels live here with the event types that enforce them because the two
travel together: adding a stage means adding it to the vocabulary and to the
event that may carry it. Emission -- measuring durations, resolving defaults
and writing to stderr -- is a separate concern and lives in
``coderabbit_install_logging``.

Examples
--------
>>> LogEvent("2026-01-01T00:00:00Z", "install", "info", 5, 0, "ok").format()
'2026-01-01T00:00:00Z stage=install level=info duration_ms=5 retry_count=0 message="ok"'
>>> TelemetryEvent("download", "success", 5).format()
'telemetry=installer stage=download outcome=success duration_ms=5 retry_count=0'
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

TELEMETRY_STAGES = frozenset({"download", "extract", "install", "publish", "verify"})
TELEMETRY_STAGES |= {"prepare"}
TELEMETRY_OUTCOMES = frozenset({"failure", "retry", "start", "success", "warning"})
TELEMETRY_OUTCOMES |= {"conflict"}
LOG_STAGES = TELEMETRY_STAGES | frozenset({"platform", "tools"})
LOG_LEVELS = frozenset({"error", "info", "warning"})
SPAN_LIFECYCLES = frozenset({"finish", "start"})


class _EventMetrics(typ.Protocol):
    """Common numeric event fields."""

    duration_ms: int
    retry_count: int


def escape_log_message(message: str) -> str:
    r"""Escape text for the single-line structured ``message`` field.

    Backslashes, double quotes, and line breaks are escaped so a message that
    quotes a path containing those characters still occupies one structured
    line. Test snapshots reuse this function to redact the escaped form of a
    temporary path as well as its literal spelling.

    Parameters
    ----------
    message
        Raw message text to place between the ``message="..."`` delimiters.

    Returns
    -------
    str
        The message with backslashes, quotes, and line breaks escaped.

    Examples
    --------
    >>> escape_log_message('say "hi"\nnext')
    'say \\"hi\\"\\nnext'
    """
    return (
        message
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


@dataclasses.dataclass(frozen=True, slots=True)
class LogEvent:
    """Structured installer log event written to stderr.

    Parameters
    ----------
    timestamp, stage, level, duration_ms, retry_count, message
        Bounded public structured-log fields.

    Raises
    ------
    ValueError
        If ``stage`` or ``level`` is unsupported.
    """

    timestamp: str
    stage: str
    level: str
    duration_ms: int
    retry_count: int
    message: str

    def __post_init__(self) -> None:
        """Validate bounded labels and clamp numeric measurements."""
        _require_member(self.stage, LOG_STAGES, "log stage")
        _require_member(self.level, LOG_LEVELS, "log level")
        _clamp_event_metrics(self)

    def format(self) -> str:
        """Return the public structured stderr representation.

        Returns
        -------
        str
        """
        return (
            f"{self.timestamp} stage={self.stage} level={self.level} "
            f"duration_ms={self.duration_ms} retry_count={self.retry_count} "
            f'message="{escape_log_message(self.message)}"'
        )


@dataclasses.dataclass(frozen=True, slots=True)
class LogMetrics:
    """Optional timing context for a structured event.

    Parameters
    ----------
    duration_ms, retry_count
    """

    duration_ms: int = 0
    retry_count: int = 0


def _clamp_event_metrics(event: object) -> None:
    """Clamp common numeric event fields to non-negative values."""
    metrics = typ.cast("_EventMetrics", event)
    object.__setattr__(event, "duration_ms", max(0, metrics.duration_ms))
    object.__setattr__(event, "retry_count", max(0, metrics.retry_count))


def _require_member(value: str, allowed: cabc.Collection[str], label: str) -> None:
    """Reject a label outside its closed vocabulary.

    Four event classes each validate two or three bounded labels, and every one
    of the seven checks is the same sentence with a different vocabulary and
    noun. The noun is passed rather than derived so ``span name``, which names
    its field differently from the other six, still reads as it always has.

    Parameters
    ----------
    value : str
        Label supplied by the caller.
    allowed : Collection[str]
        Closed vocabulary the label must belong to.
    label : str
        Noun phrase naming the field in the failure message.

    Raises
    ------
    ValueError
        If ``value`` is not a member of ``allowed``.
    """
    if value not in allowed:
        msg = f"unsupported {label}: {value}"
        raise ValueError(msg)


@dataclasses.dataclass(frozen=True, slots=True)
class TelemetryEvent:
    """Bounded telemetry event for installer operation metrics.

    Parameters
    ----------
    stage, outcome, duration_ms, retry_count
        Bounded operation labels and metrics.

    """

    stage: str
    outcome: str
    duration_ms: int = 0
    retry_count: int = 0

    def __post_init__(self) -> None:
        """Validate bounded labels and clamp numeric measurements."""
        _require_member(self.stage, TELEMETRY_STAGES, "telemetry stage")
        _require_member(self.outcome, TELEMETRY_OUTCOMES, "telemetry outcome")
        _clamp_event_metrics(self)

    def format(self) -> str:
        """Return the telemetry line this event writes to stderr.

        The ``telemetry=installer`` marker lets an operator grep the operation
        metrics apart from the per-stage log lines that share their shape.

        Returns
        -------
        str
            The whole line: marker, stage and outcome labels, then counters.
        """
        return (
            f"telemetry=installer stage={self.stage} outcome={self.outcome} "
            f"duration_ms={self.duration_ms} retry_count={self.retry_count}"
        )


@dataclasses.dataclass(frozen=True, slots=True)
class SpanEvent:
    """Bounded trace span lifecycle event for installer operations.

    Parameters
    ----------
    span, lifecycle, outcome, duration_ms, retry_count
        Bounded span lifecycle labels and metrics.

    """

    span: str
    lifecycle: str
    outcome: str
    duration_ms: int = 0
    retry_count: int = 0

    def __post_init__(self) -> None:
        """Validate bounded labels and clamp numeric measurements."""
        _require_member(self.span, TELEMETRY_STAGES, "span name")
        _require_member(self.lifecycle, SPAN_LIFECYCLES, "span lifecycle")
        _require_member(self.outcome, TELEMETRY_OUTCOMES, "span outcome")
        _clamp_event_metrics(self)

    def format(self) -> str:
        """Return the trace line this span writes to stderr.

        The ``trace=installer`` marker separates lifecycle tracing from those
        metrics, and the span name draws on the stage vocabulary, so a stage
        is spelled the same way on both lines.

        Returns
        -------
        str
            The whole line: marker, span and lifecycle labels, then counters.
        """
        return (
            f"trace=installer span={self.span} lifecycle={self.lifecycle} "
            f"outcome={self.outcome} duration_ms={self.duration_ms} "
            f"retry_count={self.retry_count}"
        )
