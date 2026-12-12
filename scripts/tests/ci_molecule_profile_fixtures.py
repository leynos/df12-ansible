"""The run directories the reporting suites are written against.

Everything that reads a published summary works in a temporary directory that
stands in for the one a gate leaves behind: scenario logs with names the
scheduler chose, and the telemetry file it wrote beside them. The collector and
the reporting step both need to build that directory, so the builders live here
rather than in whichever of the two happened to need them first.
"""

from __future__ import annotations

import typing as typ

from molecule_profile_cases import SUCCESS_CASE, recorded
from molecule_scenario_telemetry import Event, Operation, Outcome, TelemetryEvent
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

# Two scenarios, as the scheduler names them: the target it was asked to run,
# which is also the log's stem.
PACKAGES = "molecule-scenario-packages-rocky10"
SYSTEM = "molecule-scenario-system-rocky10"
# The run identity a fixture stands in for. It is both the directory's name and
# the trace stamped on every record, because that is the invariant the reader
# depends on: the scheduler bounded the suffix into each record's trace, and the
# Makefile names the log directory with the same suffix.
RUN_SUFFIX = "ci-38210798377-1"


def telemetry_line(
    target: str | None,
    *,
    outcome: Outcome = Outcome.SUCCESS,
    elapsed_ms: int | None = 1000,
    trace: str | None = RUN_SUFFIX,
) -> str:
    """Return one finished scenario telemetry record, as the scheduler writes it.

    Parameters
    ----------
    target
        The scheduled target the record describes, or ``None`` for a record
        about the run as a whole.
    outcome
        How the scenario finished.
    elapsed_ms
        The process duration in whole milliseconds, or ``None`` for a record
        that carries none.
    trace
        The run identity to stamp on the record, or ``None`` to write a record
        carrying no trace at all -- which is what a handwritten fixture and a
        run from before the field existed both look like.

    Returns
    -------
    str
        The JSON line the scheduler would have written for a finished scenario.
    """
    return TelemetryEvent(
        event=Event.FINISH,
        operation=Operation.SCENARIO,
        outcome=outcome,
        scenario=target,
        ordinal=0,
        elapsed_ms=elapsed_ms,
        worker_limit=2,
        trace=trace,
    ).render()


def start_telemetry_line(target: str, *, trace: str | None = RUN_SUFFIX) -> str:
    """Return the record the scheduler writes when it admits a scenario.

    A scheduling record carries no duration, because the scenario has not run
    yet. What it establishes is that the scenario belongs to this run.

    Returns
    -------
    str
        The JSON line naming the admitted scenario.
    """
    return TelemetryEvent(
        event=Event.START,
        operation=Operation.SCENARIO,
        outcome=Outcome.START,
        scenario=target,
        ordinal=0,
        elapsed_ms=None,
        worker_limit=2,
        trace=trace,
    ).render()


def run_telemetry_line(elapsed_ms: int, *, trace: str | None = RUN_SUFFIX) -> str:
    """Return the scheduler's own finished-run record.

    Returns
    -------
    str
        The JSON line reporting how long the scheduler held the gate.
    """
    return TelemetryEvent(
        event=Event.FINISH,
        operation=Operation.RUN,
        outcome=Outcome.SUCCESS,
        scenario=None,
        ordinal=0,
        elapsed_ms=elapsed_ms,
        worker_limit=2,
        trace=trace,
    ).render()


def log_directory(
    tmp_path: Path,
    *,
    logs: cabc.Mapping[str, str] | None = None,
    telemetry: cabc.Sequence[str] | None = None,
    suffix: str = RUN_SUFFIX,
) -> Path:
    """Return a directory holding the evidence *logs* and *telemetry* describe.

    Parameters
    ----------
    suffix
        The run identity the directory is named after. It decides which
        telemetry records the reader treats as this run's, so it must agree
        with the trace those records carry.

    Returns
    -------
    Path
        The populated directory.
    """
    directory = tmp_path / suffix
    directory.mkdir(parents=True, exist_ok=True)
    for target, text in (logs or {PACKAGES: recorded(SUCCESS_CASE)}).items():
        (directory / f"{target}.log").write_text(text, encoding="utf-8")
    if telemetry is not None:
        (directory / TELEMETRY_FILE_NAME).write_text(
            "\n".join(telemetry) + "\n", encoding="utf-8"
        )
    return directory
