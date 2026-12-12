"""What the run's retained telemetry must survive, and at what cost.

The scheduler already reports its bounded events to standard error, where a CI
job redacts them and the job's log expires. Retention writes the same lines
into the run's log directory, so they outlive the job and sit beside the
scenario logs they describe.

Two properties make that safe, and this module is about both. Retention must
*append*, because the file inside a reused directory is the record of every run
that wrote there. And no failure of it may reach an exit status: the step that
writes this runs beside a gate, so a full disk or a closed handle has to cost
one bounded diagnostic rather than a failed run or a flooded job log.

The tests work in a temporary directory and inject failure rather than provoke
it, so nothing here depends on the filesystem restraining the user running the
suite.
"""

from __future__ import annotations

import contextlib
import io
import json
import typing as typ
from pathlib import Path

import molecule_scenario_telemetry_retention as retention
import pytest
from molecule_scenario_telemetry import (
    Event,
    Operation,
    Outcome,
    TelemetryEvent,
)
from molecule_scenario_telemetry_retention import (
    CLOSE_FAILURE_DIAGNOSTIC,
    OPEN_FAILURE_DIAGNOSTIC,
    TELEMETRY_FILE_NAME,
    WRITE_FAILURE_DIAGNOSTIC,
    TelemetryFileSink,
    open_telemetry_sink,
    retaining_telemetry,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _opened(path: Path, diagnostic: cabc.Callable[[str], None]) -> TelemetryFileSink:
    """Open a sink a case needs to exist, failing the case if it cannot."""
    sink = open_telemetry_sink(path, diagnostic)
    assert sink is not None, "the case's telemetry file must be openable"
    return sink


def test_the_retained_telemetry_is_appended_for_a_later_run(tmp_path: Path) -> None:
    """A second run sharing the directory must add to the first run's records.

    The retained file is the scheduler's own account of what it did; erasing
    it on a re-run would discard the evidence for the run that wrote it.
    """
    retained = tmp_path / TELEMETRY_FILE_NAME
    retained.write_text('{"event": "start", "operation": "scheduler.run"}\n')
    sink = _opened(retained, lambda _line: None)
    sink.append_line('{"event": "finish", "operation": "scheduler.run"}')

    assert len(retained.read_text().splitlines()) == 2, (
        "retaining must append to the file rather than replacing it"
    )


def test_the_sink_creates_a_directory_the_run_has_not_made_yet(
    tmp_path: Path,
) -> None:
    """A first run into a fresh directory must still retain its records.

    The sink is built at the composition root and the scheduler creates the
    log directory separately, when the run starts. Which comes first depends
    on the caller: the CI lane's resource sampler creates the directory before
    the runtime is assembled, but a plain `make test-podman` names a fresh
    per-process directory that nothing has created. A sink that assumed its
    parent existed would drop the whole of the retained telemetry -- including
    the run duration -- whenever it was the one to run first.
    """
    diagnostics: list[str] = []
    retained = tmp_path / "absent" / "nested" / TELEMETRY_FILE_NAME
    sink = _opened(retained, diagnostics.append)

    sink.append_line('{"event": "start", "operation": "scheduler.run"}')

    assert not diagnostics, (
        "creating the parent directory is the sink's job, so it is not a failure"
    )
    assert json.loads(retained.read_text())["event"] == "start", (
        "records written into a fresh directory must survive to the file"
    )


def test_a_telemetry_file_that_cannot_be_opened_reports_once(tmp_path: Path) -> None:
    """An unopenable file must report one bounded diagnostic and stay quiet.

    The sink is created for every run, so a failure that raised would fail the
    gate and a failure that reported per event would flood the job log. A file
    standing where the parent directory has to be makes the directory
    uncreatable, which is the failure the composition-order fix moved from
    silent data loss to this diagnostic.
    """
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory")
    diagnostics: list[str] = []
    sink = open_telemetry_sink(blocker / TELEMETRY_FILE_NAME, diagnostics.append)

    assert sink is None, "an unopenable file must return no sink rather than raise"
    assert diagnostics == [OPEN_FAILURE_DIAGNOSTIC], (
        "the diagnostic must be bounded and named once"
    )


def test_retention_without_a_file_still_reports_the_stream(tmp_path: Path) -> None:
    """A run whose file cannot be opened keeps its standard-error records."""
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory")
    lines: list[str] = []
    with retaining_telemetry(str(blocker / "logs"), lines.append) as telemetry:
        telemetry.emit(
            TelemetryEvent(
                event=Event.START,
                operation=Operation.RUN,
                outcome=Outcome.START,
                worker_limit=1,
            )
        )

    assert lines[0] == OPEN_FAILURE_DIAGNOSTIC, "the failed open must be reported"
    assert json.loads(lines[1])["event"] == "start", (
        "the stream must still carry the record the file could not retain"
    )


def test_constructing_a_sink_touches_nothing() -> None:
    """Opening is a separate command, so a sink can be built with no filesystem."""
    handle = io.StringIO()
    TelemetryFileSink(handle, lambda _line: None)
    assert not handle.getvalue(), "constructing a sink must not write"


class _FailingHandle:
    """A handle that accepts nothing, standing in for a full disk.

    A permission change cannot stand in for this: the suite may run as a user
    the filesystem does not restrain, so the failure is injected rather than
    provoked.
    """

    def write(self, _line: str) -> int:
        """Refuse the write the way a full disk does."""
        message = "no space left on device"
        raise OSError(message)

    def flush(self) -> None:
        """Do nothing; the write never lands."""


def test_a_write_failure_is_reported_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file that stops accepting writes must report once, then stop trying.

    A full disk is the case: every later event would fail the same way, so one
    diagnostic says everything a reader needs and keeps the job log readable.
    """
    retained = tmp_path / TELEMETRY_FILE_NAME
    diagnostics: list[str] = []
    sink = _opened(retained, diagnostics.append)
    monkeypatch.setattr(sink, "_handle", _FailingHandle())

    sink.append_line("first")
    sink.append_line("second")

    assert diagnostics == [WRITE_FAILURE_DIAGNOSTIC], (
        "a write failure must report once and stop trying"
    )


def test_the_retaining_telemetry_writes_both_streams(tmp_path: Path) -> None:
    """One emission must reach both the reported stream and the retained file.

    The two readers have different lifetimes -- the job log is redacted and
    expires with the job, the log directory is collected -- so both have to
    receive every event.
    """
    reported: list[str] = []
    with retaining_telemetry(str(tmp_path), reported.append) as telemetry:
        telemetry.emit(
            TelemetryEvent(
                event=Event.FINISH,
                operation=Operation.RUN,
                outcome=Outcome.SUCCESS,
                elapsed_ms=305_700,
                worker_limit=2,
            )
        )
    retained = (tmp_path / TELEMETRY_FILE_NAME).read_text().strip()

    assert len(reported) == 1, "the reported stream must receive the event"
    assert json.loads(retained)["elapsed_ms"] == 305_700, (
        "the retained file must receive the same event"
    )


class _UnclosableHandle:
    """A handle whose close fails, standing in for a file on a lost mount."""

    def close(self) -> None:
        """Refuse to close the way a lost filesystem does."""
        message = "input/output error"
        raise OSError(message)


@pytest.mark.parametrize("is_failing_run", [False, True])
def test_the_retained_file_is_closed_when_the_run_ends(
    monkeypatch: pytest.MonkeyPatch, *, is_failing_run: bool
) -> None:
    """The handle must live exactly as long as the run, however the run ends."""
    handle = io.StringIO()
    monkeypatch.setattr(
        retention,
        "open_telemetry_sink",
        lambda _path, diagnostic: TelemetryFileSink(handle, diagnostic),
    )

    with contextlib.suppress(RuntimeError), retaining_telemetry("logs", print):
        assert not handle.closed, "the file must stay open while the run lasts"
        if is_failing_run:
            message = "the run failed"
            raise RuntimeError(message)

    assert handle.closed, "the file must be closed when the run ends"


def test_a_close_failure_is_reported_rather_than_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed close must not change the run's status, but must be named."""
    diagnostics: list[str] = []
    sink = TelemetryFileSink(io.StringIO(), diagnostics.append)
    monkeypatch.setattr(sink, "_handle", _UnclosableHandle())

    sink.close()

    assert diagnostics == [CLOSE_FAILURE_DIAGNOSTIC], (
        "a failed close must report one bounded diagnostic"
    )


def _unreportable(_line: str) -> None:
    """Refuse a diagnostic the way a closed standard error does."""
    message = "standard error is closed"
    raise OSError(message)


@pytest.mark.parametrize("is_failing_run", [False, True])
def test_an_unreportable_close_failure_leaves_the_run_outcome_alone(
    monkeypatch: pytest.MonkeyPatch, *, is_failing_run: bool
) -> None:
    """A close that fails, and cannot be reported, must not replace the outcome.

    The close runs while the run's status or exception is unwinding, so an
    error raised there would stand in for the gate's own result.
    """
    sink = TelemetryFileSink(io.StringIO(), _unreportable)
    monkeypatch.setattr(sink, "_handle", _UnclosableHandle())
    monkeypatch.setattr(retention, "open_telemetry_sink", lambda _path, _sink: sink)
    expected = (
        pytest.raises(RuntimeError, match="the run failed")
        if is_failing_run
        else contextlib.nullcontext()
    )

    with expected, retaining_telemetry("logs", print):
        if is_failing_run:
            message = "the run failed"
            raise RuntimeError(message)


def test_an_unwritable_report_still_reaches_the_retained_file(tmp_path: Path) -> None:
    """A failing standard error must not stop an event reaching the file.

    The reported stream comes first in the fan-out, so a raise there would
    also cost the retained copy, and with it the run's evidence.
    """
    with retaining_telemetry(str(tmp_path), _unreportable) as telemetry:
        telemetry.emit(
            TelemetryEvent(
                event=Event.START,
                operation=Operation.RUN,
                outcome=Outcome.START,
                worker_limit=1,
            )
        )

    retained = (tmp_path / TELEMETRY_FILE_NAME).read_text().strip()
    assert json.loads(retained)["event"] == "start", (
        "the retained file must still receive the event"
    )


def test_an_unwritable_open_diagnostic_does_not_stop_setup(tmp_path: Path) -> None:
    """Setup must survive a file it cannot open and a report it cannot write."""
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory")

    with retaining_telemetry(str(blocker / "logs"), _unreportable) as telemetry:
        telemetry.emit(
            TelemetryEvent(
                event=Event.START,
                operation=Operation.RUN,
                outcome=Outcome.START,
                worker_limit=1,
            )
        )

    assert not (blocker / "logs").exists(), "no retained file can exist here"
