"""Read one run's terminal telemetry out of the file the scheduler appended to.

The telemetry file is *appended* while every scenario log is truncated, so a
reused log directory holds records from several runs beside the logs of the
latest one. A reader that takes the last record for a scenario would describe
an earlier run's duration as this run's measurement, which is exactly the
confusion the timing summary exists to prevent.

Every record the scheduler writes carries the bounded form of the run suffix it
was given as its ``trace``, and the run's log directory is named with that same
suffix. So the caller establishes the identity once, and this module keeps only
the records that carry it. Two rules bound the search:

- A record whose ``trace`` differs is another run's evidence and is skipped.
- A record with no ``trace`` at all is accepted only when the file carries no
  trace anywhere. That is what a handwritten fixture or a pre-trace run looks
  like, and requiring a trace it never had would erase real evidence. Once the
  file carries any trace, an untraced record is of unknown provenance and is
  skipped.

If the identity cannot be established against a traced file, it establishes no
current-run scenario membership either. Old retained logs must then contribute
no task timings; wholly traceless evidence keeps the legacy log fallback.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import typing as typ

from molecule_profile_records import ScenarioEvidence
from molecule_scenario_policy import bounded_identifier
from molecule_scenario_telemetry import Event, Operation

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

    from molecule_telemetry_records import TelemetryRecord

__all__ = [
    "MAX_ELAPSED_MS",
    "RUN_OPERATION",
    "SCENARIO_OPERATION",
    "elapsed_seconds",
    "run_identity",
    "run_records",
    "run_seconds",
    "scenario_name",
    "scenario_records",
    "scenario_targets",
]

# The scheduler records the end of a scenario's process as this operation
# finishing. It is the only telemetry operation whose elapsed time is a
# scenario duration.
SCENARIO_OPERATION: typ.Final[str] = str(Operation.SCENARIO)
# The scheduler records the end of the whole gate as this operation finishing.
# Its elapsed time is the run duration the workflow paid for, which is neither
# the sum of the scenarios nor any single scenario's.
RUN_OPERATION: typ.Final[str] = str(Operation.RUN)

# A whole-millisecond count is the only duration the telemetry carries, and a
# float cannot hold one past this magnitude: `elapsed / 1000` raises
# `OverflowError` rather than returning an infinity. This is a sanity bound on
# a plausible gate rather than a float limit -- three centuries of milliseconds
# is already absurd -- and a record beyond it is treated as carrying no
# duration, because the reader must describe a failed run rather than add a
# failure of its own.
MAX_ELAPSED_MS = 10**13


def run_identity(log_directory: pathlib.Path, run_suffix: str | None) -> str | None:
    """Return the bounded identity of the run whose evidence *log_directory* holds.

    Parameters
    ----------
    log_directory
        The run's log directory.
    run_suffix
        The run suffix the caller resolved, such as the value the gate was
        given, or ``None`` to take the directory's own name.

    Returns
    -------
    str | None
        The trace the scheduler stamped on this run's records, or ``None``
        when no identity can be established. A named suffix wins because a
        caller that knows the identity should not have it inferred from a path
        the workflow was free to choose; the directory's name is the fallback
        for a caller that names none, because the Makefile names the directory
        with the same suffix, and :func:`~ci_run_inventory.scenario_inventory`
        reads it that way. Both are reduced with the same bounded derivation
        the scheduler applied, so neither can disagree with the trace it is
        compared to.

        A suffix the caller supplied but left empty is not the same as none:
        it states that no identity is established, and the directory's name is
        not used in its place. The Makefile's own fallback would then be an
        empty final path component, whose ``Path`` name is the parent directory
        rather than the run, so substituting it would name a directory no gate
        wrote.

    Examples
    --------
    >>> import pathlib
    >>> run_identity(pathlib.Path("/logs/local"), "ci-7-1")
    'ci-7-1'
    >>> run_identity(pathlib.Path("/logs/ci-7-1"), None)
    'ci-7-1'
    >>> run_identity(pathlib.Path("/logs/ci-7-1"), "")
    >>> run_identity(pathlib.Path("/"), None) is None
    True
    """
    raw = log_directory.name if run_suffix is None else run_suffix
    return bounded_identifier(raw) if raw else None


def _belongs(
    record: TelemetryRecord, trace: str | None, *, carries_traces: bool
) -> bool:
    """Return whether *record* is this run's evidence.

    Returns
    -------
    bool
        ``True`` for a record that carries this run's trace, and for an
        untraced record in a file that carries no trace anywhere. An untraced
        record beside a traced one has no provenance and is nobody's.
    """
    recorded = record.trace
    if recorded == trace:
        return True
    return recorded is None and not carries_traces


def _has_traces(records: cabc.Iterable[TelemetryRecord | None]) -> bool:
    """Determine whether decoded telemetry establishes any run identities.

    Returns
    -------
    bool
        Whether any readable record carries a nonempty textual trace. Invalid
        lines and empty objects cannot establish traced provenance.
    """
    return any(record is not None and record.trace for record in records)


def _latest_lifecycle(records: list[TelemetryRecord]) -> list[TelemetryRecord]:
    """Keep only records after the latest matching scheduler run start.

    Returns
    -------
    list[TelemetryRecord]
        The latest lifecycle, or all records when no run start is present.
    """
    latest: list[TelemetryRecord] = []
    for record in records:
        if record.operation == RUN_OPERATION and record.event == str(Event.START):
            latest.clear()
        latest.append(record)
    return latest


def run_records(
    records: cabc.Iterable[TelemetryRecord | None], trace: str | None
) -> list[TelemetryRecord]:
    """Read the latest lifecycle belonging to the requested run identity.

    Parameters
    ----------
    records
        Decoded scheduler telemetry, possibly containing several runs.
    trace
        The run's bounded identity, or ``None`` when no identity is established.

    Returns
    -------
    list[TelemetryRecord]
        Decoded records matching this run, starting at its latest scheduler
        start marker. Reusing a suffix sequentially cannot resurrect an earlier
        lifecycle. A fixture with no lifecycle markers keeps all matching
        records. Untraced records are accepted only when the whole file is
        traceless; an unestablished identity against a traced file returns none.
    """
    parsed = [record for record in records if record is not None]
    carries_traces = _has_traces(parsed)
    if trace is None and carries_traces:
        return []
    return _latest_lifecycle([
        record
        for record in parsed
        if _belongs(record, trace, carries_traces=carries_traces)
    ])


def elapsed_seconds(record: TelemetryRecord) -> float | None:
    """Return one telemetry record's duration in seconds, when it has one.

    Returns
    -------
    float | None
        The recorded duration, or ``None`` for a record that carries no
        readable one. ``bool`` is excluded deliberately: it is an ``int``
        subclass, and ``true`` is not a measurement in milliseconds.
    """
    elapsed = record.elapsed_ms
    if not isinstance(elapsed, int) or isinstance(elapsed, bool):
        return None
    return elapsed / 1000 if abs(elapsed) <= MAX_ELAPSED_MS else None


def scenario_name(record: TelemetryRecord) -> str | None:
    """Return a bounded scenario identity from a scenario lifecycle record.

    Returns
    -------
    str | None
        The scenario identity, or ``None`` for malformed or unrelated records.
    """
    if record.operation != SCENARIO_OPERATION:
        return None
    if record.event not in {str(Event.START), str(Event.FINISH)}:
        return None
    scenario = record.scenario
    if not isinstance(scenario, str) or not scenario.isascii():
        return None
    return scenario if bounded_identifier(scenario) == scenario else None


def scenario_records(
    records: cabc.Iterable[TelemetryRecord | None], trace: str | None
) -> dict[str, ScenarioEvidence]:
    """Return each of this run's scenarios' terminal evidence, by identity.

    Parameters
    ----------
    records
        Decoded telemetry, read once by the caller.
    trace
        This run's bounded identity, or ``None`` when it could not be
        established.

    Returns
    -------
    dict[str, ScenarioEvidence]
        Bounded scenario identity to its recorded outcome and whole process
        duration. The last finishing record for an identity wins, so a retried
        scenario is reported by how it finally ended. Missing values remain
        ``None`` rather than becoming a zero or the status ``"None"``.
    """
    evidence: dict[str, ScenarioEvidence] = {}
    for record in run_records(records, trace):
        scenario = scenario_name(record)
        if record.event != str(Event.FINISH) or scenario is None:
            continue
        evidence[scenario] = ScenarioEvidence(
            outcome=record.outcome,
            process_seconds=elapsed_seconds(record),
        )
    return evidence


def scenario_targets(
    records: cabc.Iterable[TelemetryRecord | None], trace: str | None
) -> set[str] | None:
    """Return this run's admitted scenarios, or ``None`` for legacy evidence.

    Parameters
    ----------
    records
        Decoded scheduler telemetry records.
    trace
        The bounded identity of the run being reported.

    Returns
    -------
    set[str] | None
        Scenario identities from matching start or finish records. The scheduler
        opens and truncates the log before either record can be emitted, so
        these records establish which logs belong to this run. ``None`` means
        the file carries no traces and the documented legacy log fallback
        applies; an empty set means traced evidence names no scenarios for the
        requested run, so old logs must not be attributed to it.
    """
    parsed = tuple(records)
    if not _has_traces(parsed):
        return None
    return {
        scenario
        for record in run_records(parsed, trace)
        if (scenario := scenario_name(record)) is not None
    }


def run_seconds(
    records: cabc.Iterable[TelemetryRecord | None], trace: str | None
) -> float | None:
    """Return this run's recorded duration, when its telemetry recorded one.

    Returns
    -------
    float | None
        The run duration in seconds, or ``None`` when the telemetry carries no
        finished record for this run -- which is what a gate killed part-way
        leaves, and what an unestablished identity leaves.
    """
    duration: float | None = None
    for record in run_records(records, trace):
        if record.operation != RUN_OPERATION:
            continue
        if record.event != str(Event.FINISH):
            continue
        if (seconds := elapsed_seconds(record)) is not None:
            duration = seconds
    return duration
