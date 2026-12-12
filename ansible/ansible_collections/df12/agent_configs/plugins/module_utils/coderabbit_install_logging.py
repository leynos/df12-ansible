"""Emit bounded CodeRabbit installer status, log, telemetry, and trace output.

The event vocabulary and its validation live in ``coderabbit_install_events``;
the human-readable status lines live in ``coderabbit_install_console``. This
module is the emission boundary between them: it measures durations, resolves
default metrics, and writes the structured event stream to stderr.

The moved names are re-exported so existing importers are unaffected:
``LogMetrics``, ``LogEvent``, ``TelemetryEvent`` and ``SpanEvent`` remain
importable from here, and the installer facade in ``coderabbit_install``
continues to publish them.
"""

from __future__ import annotations

import datetime as dt
import sys
import time
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_console import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    print_error,
    print_logo_art,
    print_status,
    print_success,
    print_warning,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_events import (  # ruff: ignore[line-too-long] - Ansible collection imports use canonical fully-qualified paths.
    LogEvent,
    LogMetrics,
    SpanEvent,
    TelemetryEvent,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "LogEvent",
    "LogMetrics",
    "SpanEvent",
    "TelemetryEvent",
    "elapsed_metrics",
    "elapsed_ms",
    "emit_lifecycle",
    "emit_preparation_events",
    "emit_span",
    "emit_telemetry",
    "log_and_close",
    "log_event",
    "print_error",
    "print_logo_art",
    "print_status",
    "print_success",
    "print_warning",
    "start_lifecycle",
    "timestamp_utc",
]


def _resolved_metrics(metrics: LogMetrics | None) -> LogMetrics:
    """Return non-negative metrics for structured stderr output."""  # ruff: ignore[docstring-missing-returns] - Internal helper has a concise local contract.
    resolved = metrics or LogMetrics()
    return LogMetrics(
        duration_ms=max(0, resolved.duration_ms),
        retry_count=max(0, resolved.retry_count),
    )


def _emit_formatted_event(event: LogEvent | TelemetryEvent | SpanEvent) -> None:
    """Print a formatted installer event to stderr."""
    print(event.format(), file=sys.stderr)


def _emit_resolved[EventT: (LogEvent, TelemetryEvent, SpanEvent)](
    event_cls: type[EventT],
    metrics: LogMetrics | None,
    **fields: str,
) -> None:
    """Resolve metrics and emit the constructed event to stderr."""
    resolved = _resolved_metrics(metrics)
    _emit_formatted_event(
        event_cls(
            duration_ms=resolved.duration_ms,
            retry_count=resolved.retry_count,
            **fields,
        )
    )


def timestamp_utc() -> str:
    """Return the current UTC timestamp in installer log format.

    Returns
    -------
    str
        ``YYYY-MM-DDTHH:MM:SSZ`` in UTC.
    """
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def elapsed_ms(started_at: float, finished_at: float | None = None) -> int:
    """Return a non-negative elapsed duration in milliseconds.

    Parameters
    ----------
    started_at, finished_at
        Monotonic operation start and optional finish time.

    Returns
    -------
    int
        Elapsed milliseconds, clamped to zero.
    """
    end_time = time.monotonic() if finished_at is None else finished_at
    return max(0, int((end_time - started_at) * 1000))


def elapsed_metrics(started_at: float, *, retry_count: int = 0) -> LogMetrics:
    """Build the metrics for an event closing an operation that began earlier.

    Thirteen boundaries across the installer measure themselves the same way:
    read the monotonic clock, subtract the start, and hand the result to
    ``LogMetrics``. Two of them also report how many retries were spent. That
    is one construction with two inputs, so it is written once.

    The clamp lives in ``elapsed_ms`` and the retry count is passed through
    unchanged, exactly as the call sites did before.

    Parameters
    ----------
    started_at : float
        Monotonic time the operation began, as returned by ``time.monotonic``.
    retry_count : int
        Retries spent since then. Defaults to zero.

    Returns
    -------
    LogMetrics
        The elapsed duration and retry count for the closing event.
    """
    return LogMetrics(duration_ms=elapsed_ms(started_at), retry_count=retry_count)


def emit_telemetry(
    stage: str,
    outcome: str,
    metrics: LogMetrics | None = None,
) -> None:
    """Write a bounded telemetry event to stderr.

    Parameters
    ----------
    stage, outcome, metrics
        Bounded operation labels and optional metrics.

    """
    _emit_resolved(TelemetryEvent, metrics, stage=stage, outcome=outcome)


def emit_lifecycle(
    span_name: str,
    *,
    started: bool = False,
    outcome: str,
    metrics: LogMetrics | None = None,
) -> None:
    """Emit the span and telemetry pair recording one operation boundary.

    Every stage of the installer -- download, extract, install, publish,
    verify -- reports its boundaries twice over: once as a trace span and once
    as a telemetry event, with the same stage, outcome and metrics. The two
    calls were written out adjacently fifteen times, so a stage that reported
    one and forgot the other would go unnoticed.

    A start boundary carries no metrics and always closes as ``start``; a
    finish boundary reports the metrics accumulated since the stage opened.
    They travel as one call so the pairing cannot drift, and the ``started``
    flag is what distinguishes them rather than a nullable timestamp: a start
    event has no elapsed time to report.

    Parameters
    ----------
    span_name : str
        Bounded stage name, such as ``download`` or ``publish``.
    started : bool
        Whether this is the opening boundary. Defaults to ``False``, a close.
    outcome : str
        Bounded outcome label, such as ``start``, ``success`` or ``failure``.
    metrics : LogMetrics or None
        Timing and retry counts; ignored for an opening boundary.

    Raises
    ------
    ValueError
        If either emitted event rejects the supplied bounded labels.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the event constructors this delegates to.
    if started:
        emit_span(span_name, "start", outcome)
        emit_telemetry(span_name, outcome)
        return
    emit_span(span_name, "finish", outcome, metrics)
    emit_telemetry(span_name, outcome, metrics)


def start_lifecycle(
    span_name: str, *, now: cabc.Callable[[], float] = time.monotonic
) -> float:
    """Open a lifecycle stage and return its monotonic start time.

    Parameters
    ----------
    span_name : str
        Bounded stage name, such as ``download`` or ``verify``.
    now : collections.abc.Callable[[], float]
        Clock seam. Defaults to ``time.monotonic``; callers that need a
        deterministic duration inject their own reading.

    Returns
    -------
    float
        Monotonic clock reading taken when the stage opened.
    """
    started_at = now()
    emit_lifecycle(span_name, started=True, outcome="start")
    return started_at


def _level_for(outcome: str) -> str:
    """Return the log level a boundary close reports its outcome at.

    A failure is something an operator has to act on and a success is progress
    they may want to watch, so the outcome fixes the level.

    Returns
    -------
    str
        ``info`` for a successful outcome, ``error`` for any other.
    """
    return "info" if outcome == "success" else "error"


class _ClosingLogLine(typ.TypedDict):
    """The log half of a boundary close, travelling beside the trace pair."""

    message: str
    stage: typ.NotRequired[str]
    retry_count: typ.NotRequired[int]


def log_and_close(
    span_name: str,
    outcome: str,
    started_at: float,
    **options: typ.Unpack[_ClosingLogLine],
) -> None:
    """Record one operation outcome and close its span and telemetry pair.

    Seven boundaries report themselves in the same three ordered steps:
    measure the elapsed time, write the structured log line, and close the
    span and telemetry pair with those same metrics. Written out per boundary,
    the order was a convention rather than a rule, so a boundary that logged
    without closing would leave a span open and one that closed before logging
    would interleave the two streams differently.

    The log line comes first, as it always did, and the close reuses the very
    metrics the log carried, so the reported duration is the same in both.

    ``options["stage"]`` defaults to ``span_name`` because six of the seven
    boundaries log under the name they trace; publishing logs under
    ``install``, the operation the operator asked for, while its span stays
    ``publish``. The two names are passed separately rather than derived so
    that deliberate difference survives.

    The log level is not a parameter: all seven boundaries pair ``success``
    with ``info`` and ``failure`` with ``error``, so the outcome already
    determines it. Keeping it derived is what stops a boundary from logging a
    failure at ``info`` and leaving the operator to find the trace instead.

    Parameters
    ----------
    span_name : str
        Bounded stage name the span and telemetry events carry.
    outcome : str
        Bounded outcome label, such as ``success`` or ``failure``.
    started_at : float
        Monotonic time the operation began.
    **options : _ClosingLogLine
        ``message`` is the public text for the recorded line.
        ``stage`` names the log stage when it differs from ``span_name``;
        ``retry_count`` reports retries spent since ``started_at``.

    Raises
    ------
    ValueError
        If either emitted event rejects the supplied bounded labels.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the event constructors this delegates to.
    metrics = elapsed_metrics(started_at, retry_count=options.get("retry_count", 0))
    log_event(
        options.get("stage") or span_name,
        _level_for(outcome),
        options["message"],
        metrics,
    )
    emit_lifecycle(span_name, outcome=outcome, metrics=metrics)


def emit_preparation_events(outcome: str, started_at: float | None = None) -> None:
    """Emit bounded directory-preparation span and telemetry events.

    Parameters
    ----------
    outcome
        The bounded preparation outcome to record. ``"start"`` opens the
        operation; terminal outcomes close it.
    started_at
        Monotonic operation start time for a terminal outcome. It is ignored
        for the start event.

    Raises
    ------
    ValueError
        If a terminal outcome has no start timestamp, or either emitted event
        rejects the supplied bounded outcome.

    Notes
    -----
    Each call emits one ``prepare`` trace span event and one telemetry event.
    Start events carry zero metrics; terminal events report elapsed time.
    """
    if outcome == "start":
        emit_lifecycle("prepare", started=True, outcome=outcome)
        return
    if started_at is None:
        msg = "terminal preparation events require a start timestamp"
        raise ValueError(msg)
    emit_lifecycle(
        "prepare", outcome=outcome, metrics=LogMetrics(elapsed_ms(started_at))
    )


def emit_span(
    span: str,
    lifecycle: str,
    outcome: str,
    metrics: LogMetrics | None = None,
) -> None:
    """Write a bounded trace span lifecycle event to stderr.

    Parameters
    ----------
    span, lifecycle, outcome, metrics
        Bounded span labels and optional metrics.

    """
    _emit_resolved(SpanEvent, metrics, span=span, lifecycle=lifecycle, outcome=outcome)


def log_event(
    stage: str,
    level: str,
    message: str,
    metrics: LogMetrics | None = None,
) -> None:
    """Write a structured installer event to stderr.

    Parameters
    ----------
    stage, level, message, metrics
        Bounded log labels, public message, and optional metrics.
    """
    _emit_resolved(
        LogEvent,
        metrics,
        timestamp=timestamp_utc(),
        stage=stage,
        level=level,
        message=message,
    )
