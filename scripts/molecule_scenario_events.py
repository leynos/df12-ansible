"""Build bounded telemetry events for one scheduler lifecycle point.

Every process-lifecycle event the scheduler emits is assembled here, from a
fixed operation label and a subject that carries only bounded values: a scenario
identity, the scenario's scheduled position, the configured worker limit, and
either an exit status or an elapsed duration. Interruption events are assembled
here too, from the signal number alone. Log paths, temporary paths, command
arguments, environment values, and log contents never reach an event.

:class:`_RunServices` bundles the validated configuration with the injected
adapters, so every lifecycle helper receives one object instead of repeating the
configuration and the adapters as separate arguments, and the bounded event
vocabulary derived from the configuration lives there too. Its one
``process_subject`` builder is the single home of process-subject construction,
so a scenario process and a cleanup process cannot describe themselves
differently; the operation label a caller supplies travels to the event
separately, because it labels the event rather than the measurement.

What a process event traces is described by a :class:`_ProcessSpan` rather than
by loose arguments, because a cleanup carries one fact a scenario does not: the
scenario whose containers it tears down. Naming that scenario as the span's
parent is what lets a collector treat the cleanup as work done for the scenario
instead of a second, unrelated process that merely shares its ordinal.
"""

import dataclasses

from molecule_scenario_policy import RunnerConfig, bounded_identifier
from molecule_scenario_protocols import SchedulerRuntime
from molecule_scenario_telemetry import (
    Event,
    Operation,
    Outcome,
    TelemetryEvent,
    return_code_fields,
)


@dataclasses.dataclass(frozen=True, slots=True)
class _ProcessSpan:
    """Identify one traced process lifecycle point and the work it belongs to.

    A span is what a run's trace is made of: the scenario or cleanup it concerns,
    the scheduled position of the owning scenario, and, for work an operation
    performs on behalf of another, that operation's identity. Carrying the three
    as one value keeps the single subject builder within this repository's
    four-argument limit as the vocabulary it describes grows.

    Parameters
    ----------
    identity:
        Scenario or cleanup target, bounded before it reaches the event.
    ordinal:
        Position of the owning scenario in the scheduled target list.
    parent:
        Bounded identity of the operation this span belongs to. A cleanup names
        the scenario it tears down; a scenario span has no parent, because the
        run identity every event already carries is what it hangs from.
    """

    identity: str
    ordinal: int
    parent: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class _ProcessSubject:
    """Identify one bounded scenario or cleanup process lifecycle point.

    Parameters
    ----------
    identity:
        Scenario or cleanup target, bounded before it reaches the event.
    ordinal:
        Position of the owning scenario in the scheduled target list.
    worker_limit:
        Configured maximum number of concurrent scenario processes.
    returncode:
        Process exit status, absent while the process still runs.
    elapsed_ms:
        Whole-millisecond duration, absent until the process has finished.
    parent:
        Bounded identity of the operation this process performs work for,
        absent when the process is the scenario itself.
    """

    identity: str
    ordinal: int
    worker_limit: int
    returncode: int | None = None
    elapsed_ms: int | None = None
    parent: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class RunCounts:
    """Optional bounded counts a scheduler run event reports.

    Parameters
    ----------
    elapsed_ms:
        Wall-clock duration in whole milliseconds.
    queue_depth:
        Targets not yet admitted.
    active_high_water:
        Most scenario processes active at once.
    """

    elapsed_ms: int | None = None
    queue_depth: int | None = None
    active_high_water: int | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class _RunServices:
    """Bundle the run configuration with the injected adapters.

    Parameters
    ----------
    config:
        Validated scheduler configuration.
    runtime:
        Infrastructure adapters this run performs its side effects through.
    """

    config: RunnerConfig
    runtime: SchedulerRuntime

    def run_event(
        self,
        event: Event,
        outcome: Outcome,
        *,
        counts: RunCounts | None = None,
    ) -> TelemetryEvent:
        """Build one bounded scheduler run event.

        Returns
        -------
        TelemetryEvent
            Event carrying the run operation, the fixed outcome, the configured
            worker limit, and the optional elapsed duration, queue depth and
            active-worker high-water mark carried by *counts*.
        """
        counts = counts or RunCounts()
        return TelemetryEvent(
            event=event,
            operation=Operation.RUN,
            outcome=outcome,
            elapsed_ms=counts.elapsed_ms,
            worker_limit=self.config.jobs,
            queue_depth=counts.queue_depth,
            active_high_water=counts.active_high_water,
        )

    def process_subject(
        self,
        span: _ProcessSpan,
        *,
        started_at: float | None = None,
        returncode: int | None = None,
    ) -> _ProcessSubject:
        """Return the bounded subject for one process lifecycle point.

        Parameters
        ----------
        span:
            Identity, scheduled position, and owning operation to report.
        started_at:
            Clock reading taken when the child started. When omitted the event
            reports no elapsed time, as a start event should.
        returncode:
            Process exit status, absent while the process still runs.

        Returns
        -------
        _ProcessSubject
            Subject carrying the span's identity, the configured worker limit,
            and the operation that owns it.

        Notes
        -----
        This is the one home of process-subject construction, so a scenario
        process and a cleanup process cannot drift apart. The measurements are
        keyword-only because this repository caps a callable at four arguments
        and counts keyword-only parameters; the span arrives as one value so the
        builder stays at three as the span itself describes more.
        """
        return _ProcessSubject(
            span.identity,
            span.ordinal,
            self.config.jobs,
            returncode=returncode,
            elapsed_ms=self.elapsed_since(started_at),
            parent=span.parent,
        )

    def elapsed_since(self, started_at: float | None) -> int | None:
        """Return the whole milliseconds elapsed since *started_at*.

        Parameters
        ----------
        started_at:
            Clock reading taken when the process started, or ``None`` when no
            measurement is available.

        Returns
        -------
        int | None
            Non-negative elapsed milliseconds, or ``None`` when *started_at* is
            absent.
        """
        if started_at is None:
            return None
        return _elapsed_milliseconds(started_at, self.runtime.clock.monotonic())


def _elapsed_milliseconds(started_at: float, finished_at: float) -> int:
    """Return the whole-millisecond duration between two clock readings.

    Returns
    -------
    int
        Non-negative elapsed milliseconds.
    """
    return max(int((finished_at - started_at) * 1000), 0)


def _interrupt_event(
    event: Event,
    outcome: Outcome,
    signum: int,
    worker_limit: int,
) -> TelemetryEvent:
    """Build one bounded interruption telemetry event.

    The event carries the signal number and the configured worker limit only:
    no process identity, no scenario identity, and no handler state.

    Returns
    -------
    TelemetryEvent
        Bounded event describing one interrupt receipt or forwarding step.
    """
    return TelemetryEvent(
        event=event,
        operation=Operation.INTERRUPT,
        outcome=outcome,
        signal=signum,
        worker_limit=worker_limit,
    )


def _process_event(
    event: Event,
    outcome: Outcome,
    operation: Operation,
    subject: _ProcessSubject,
) -> TelemetryEvent:
    """Build one bounded process-lifecycle telemetry event.

    *operation* labels the event rather than the measurement, so it is supplied
    by the caller that knows which lifecycle point it is reporting.

    ``subject.identity`` is bounded before it reaches the event, so a target
    that carries path separators or unbounded text can never leak into the
    stream.

    Returns
    -------
    TelemetryEvent
        Bounded event describing one scenario or cleanup lifecycle point, with
        the owning operation named as its parent when it performs work for one.
    """
    exit_status, terminating_signal = return_code_fields(subject.returncode)
    return TelemetryEvent(
        event=event,
        operation=operation,
        outcome=outcome,
        scenario=bounded_identifier(subject.identity),
        ordinal=subject.ordinal,
        exit_status=exit_status,
        signal=terminating_signal,
        elapsed_ms=subject.elapsed_ms,
        worker_limit=subject.worker_limit,
        parent=(None if subject.parent is None else bounded_identifier(subject.parent)),
    )
