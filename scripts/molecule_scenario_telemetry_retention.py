"""Retain the bounded telemetry stream as one file inside the run's log store.

The scheduler already reports its bounded events to standard error. A CI job
redacts that stream, so the records survive only as long as the job's own log
does, and a scenario duration cannot be quoted beside the scenario log it
describes. This module writes the same lines into the run's log directory as
well, where the retained-log step collects them with the scenario logs.

Three properties make that safe to add beside the existing stream.

The file is *appended*, because the scheduler's own record of what it did
belongs with the logs of the scenarios it scheduled: a later run that reuses
the directory adds its records instead of erasing the evidence for the run
that wrote them.

No failure can change an exit status. The scheduler's job is to run the
scenarios, and a full disk or an unwritable directory is a reporting problem,
not a reason to fail a gate or to stop reporting failures. Every line is
flushed as it is written and every error is swallowed after one bounded
diagnostic, so retention cannot fail a run and a run killed by a signal still
leaves every record emitted before it. The diagnostics themselves go to
standard error, which can fail too, so a diagnostic that cannot be written is
dropped rather than raised.

The file lives exactly as long as the run. :func:`retaining_telemetry` opens it
when the run starts and closes it when the run ends, however the run ends.
"""

import collections.abc as cabc
import contextlib
import pathlib
import typing as typ

from molecule_scenario_telemetry import JsonLineTelemetry, Telemetry, TelemetryEvent

__all__ = [
    "TELEMETRY_FILE_NAME",
    "TelemetryFileSink",
    "open_telemetry_sink",
    "retaining_telemetry",
]

# The name the retained telemetry occupies in the run's log directory. It ends
# in the extension the retained artifact already collects, so no extra upload
# path or retention rule is needed to keep it.
TELEMETRY_FILE_NAME = "scheduler-telemetry.jsonl"

# Reported at most once, when the file stops accepting writes. Each names the
# file it could not write but never the failing path: the diagnostic is a
# bounded message, not a filesystem report.
WRITE_FAILURE_DIAGNOSTIC = (
    f"scenario telemetry unavailable (file: {TELEMETRY_FILE_NAME})"
)
OPEN_FAILURE_DIAGNOSTIC = f"scenario telemetry not opened (file: {TELEMETRY_FILE_NAME})"
CLOSE_FAILURE_DIAGNOSTIC = (
    f"scenario telemetry not closed (file: {TELEMETRY_FILE_NAME})"
)


class TelemetryFileSink:
    """Append rendered telemetry lines to one open file, failing soft.

    Parameters
    ----------
    handle:
        The file, already open for appending. :func:`open_telemetry_sink` is
        what opens it, so constructing a sink touches nothing.
    diagnostic:
        Sink for the single line reporting that the file stopped accepting
        writes. Called at most once, so a full disk cannot flood the job's log
        with one message per telemetry event.

    Examples
    --------
    >>> import io
    >>> handle = io.StringIO()
    >>> diagnostics: list[str] = []
    >>> sink = TelemetryFileSink(handle, diagnostics.append)
    >>> sink.append_line('{"event": "start"}')
    >>> handle.getvalue().strip(), diagnostics
    ('{"event": "start"}', [])
    """

    def __init__(
        self, handle: typ.IO[str], diagnostic: cabc.Callable[[str], None]
    ) -> None:
        """Hold the open *handle* and where to report its failure."""
        self._diagnostic = diagnostic
        self._handle = handle
        self._is_broken = False

    def append_line(self, line: str) -> None:
        """Append one rendered telemetry *line*, giving up quietly on failure.

        Each line is flushed as it is written, so a run killed by a signal
        still leaves every record emitted before the signal rather than losing
        whatever the process had buffered.
        """
        if self._is_broken:
            return
        try:
            self._handle.write(f"{line}\n")
            self._handle.flush()
        except OSError:
            self._is_broken = True
            self._diagnostic(WRITE_FAILURE_DIAGNOSTIC)

    def close(self) -> None:
        """Close the file, reporting a failure instead of raising it.

        Every line was flushed as it was written, so a failed close loses no
        record and must not change the run's status. A file that already
        failed has reported once, and is not reported again. The report itself
        goes to standard error, which can fail too; that failure is dropped,
        because it runs while the run's own status or exception is unwinding.
        """
        try:
            self._handle.close()
        except OSError:
            if not self._is_broken:
                self._is_broken = True
                with contextlib.suppress(OSError):
                    self._diagnostic(CLOSE_FAILURE_DIAGNOSTIC)


class FanOutTelemetry:
    """Send every telemetry event to more than one collector.

    The scheduler's records have two readers with different lifetimes: the job
    log, which is redacted and expires with the job, and the run's log
    directory, which is collected with the scenario logs. Fanning out keeps
    both while leaving the scheduler with the single telemetry object it
    already emits to.

    Parameters
    ----------
    sinks:
        Collectors that each receive every event, in the order given.
    """

    def __init__(self, sinks: cabc.Sequence[Telemetry]) -> None:
        """Bind the telemetry collectors that share this run's events."""
        self._sinks = tuple(sinks)

    def emit(self, event: TelemetryEvent) -> None:
        """Record *event* in every bound sink."""
        for sink in self._sinks:
            sink.emit(event)


def _fail_soft(diagnostic: cabc.Callable[[str], None]) -> cabc.Callable[[str], None]:
    """Wrap *diagnostic* so a failure to write it is dropped.

    Returns
    -------
    cabc.Callable[[str], None]
        A reporter that calls *diagnostic* and suppresses its ``OSError``.
    """

    def report(line: str) -> None:
        """Write *line* through *diagnostic*, or drop it if that fails."""
        with contextlib.suppress(OSError):
            diagnostic(line)

    return report


def open_telemetry_sink(
    path: pathlib.Path, diagnostic: cabc.Callable[[str], None]
) -> TelemetryFileSink | None:
    """Open *path* for appending and return a sink for it, if that is possible.

    The parent directory is created here rather than assumed. The sink is
    opened while the run's runtime is assembled, and the scheduler creates the
    log directory separately, when the run starts. The two are in either order
    depending on the caller: the CI lane's sampler happens to create the
    directory first, while a plain `make test-podman` names a fresh per-process
    directory and creates nothing until the run begins. Creating it here makes
    the sink correct under both.

    Parameters
    ----------
    path:
        File the retained telemetry is appended to. Append mode is what lets a
        second run share the directory without discarding the first run's
        records.
    diagnostic:
        Sink for the bounded message reporting that the file could not be
        opened, and for the sink's own later write failure.

    Returns
    -------
    TelemetryFileSink | None
        The sink, or ``None`` after one diagnostic when the directory or file
        cannot be created: an unwritable parent, or a file standing where a
        directory has to be, must not raise out of a gate's setup.

    Examples
    --------
    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     retained = pathlib.Path(directory) / "nested" / TELEMETRY_FILE_NAME
    ...     sink = open_telemetry_sink(retained, print)
    ...     sink.append_line('{"event": "start"}')
    ...     print(retained.read_text().strip())
    {"event": "start"}
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a", encoding="utf-8")
    except OSError:
        diagnostic(OPEN_FAILURE_DIAGNOSTIC)
        return None
    return TelemetryFileSink(handle, diagnostic)


@contextlib.contextmanager
def retaining_telemetry(
    log_directory: str, diagnostic: cabc.Callable[[str], None]
) -> cabc.Iterator[Telemetry]:
    """Yield telemetry that both reports one run's events and retains them.

    The retained file is closed when the block exits, however it exits, so the
    handle lives exactly as long as the run that writes to it.

    Parameters
    ----------
    log_directory:
        Host directory the run's retained scenario logs are written into. The
        telemetry file is placed beside them so the existing retained-log step
        collects it without any new upload path.
    diagnostic:
        Sink for the bounded message reporting that a run's retention is
        unavailable. It is also where the machine-readable records are
        reported on standard error, so passing only one sink keeps the two
        streams together.

    Yields
    ------
    Telemetry
        Collector that reports each event and appends it to the retained file.

    Examples
    --------
    >>> import json
    >>> import tempfile
    >>> from molecule_scenario_telemetry import Event, Operation, Outcome
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     with retaining_telemetry(directory, lambda _line: None) as telemetry:
    ...         telemetry.emit(
    ...             TelemetryEvent(
    ...                 event=Event.START,
    ...                 operation=Operation.RUN,
    ...                 outcome=Outcome.START,
    ...                 worker_limit=1,
    ...             )
    ...         )
    ...     path = pathlib.Path(directory) / TELEMETRY_FILE_NAME
    ...     record = json.loads(path.read_text())
    >>> record["event"], record["operation"], record["worker_limit"]
    ('start', 'scheduler.run', 1)
    """
    # Standard error can fail as well: a closed pipe, or a full disk behind a
    # redirect. Reporting must not stop the run, setup, or the fan-out to the
    # retained file, so every diagnostic and reported record is written fail-soft.
    report = _fail_soft(diagnostic)
    reporting = JsonLineTelemetry(report)
    retained = open_telemetry_sink(
        pathlib.Path(log_directory) / TELEMETRY_FILE_NAME, report
    )
    if retained is None:
        yield reporting
        return
    try:
        yield FanOutTelemetry([reporting, JsonLineTelemetry(retained.append_line)])
    finally:
        retained.close()
