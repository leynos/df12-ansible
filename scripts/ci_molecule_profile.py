"""Turn one run's retained evidence into the published timing summary.

The inputs are exactly what the gate already leaves behind: one log per
scenario under the run's log directory, and the scheduler's bounded telemetry
recorded beside them. This module joins the two, renders the summary, and
writes it where the workflow can publish it.

Both of the properties that matter here are about what happens when something
is missing.

A scenario's log may be absent, unreadable, or written by a run that failed
part-way, and its telemetry record may be absent because the run was killed
before the scheduler emitted one. Each of those is reported as an unmeasured
figure rather than as an error: the summary's job is to describe the evidence
that exists, and a run whose gate just failed is precisely when a reader needs
to see how far it got. A file that exists but cannot be read is still named, as
a diagnostic on standard error and in the evidence file, so an unreadable file
is never mistaken for one that was never written. The process exits zero even
when it can read nothing at all, so a reporting problem can never stand in for
-- or mask -- the gate's own failure status.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

import argparse
import collections.abc as cabc
import dataclasses
import json
import pathlib
import sys
import typing as typ

from ci_evidence_reads import (
    TelemetryRead,
    TelemetryStatus,
    log_text,
    read_telemetry,
    retained_logs,
)
from ci_molecule_telemetry import (
    run_identity,
    run_seconds,
    scenario_records,
    scenario_targets,
)
from ci_step_summary import append_markdown_summary
from molecule_profile_parser import parse_scenario_log
from molecule_profile_records import ScenarioEvidence, ScenarioReading
from molecule_profile_serialization import profile_reading
from molecule_profile_summary import render_report
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME

__all__ = [
    "GateEvidence",
    "collect_gate_evidence",
    "main",
    "read_diagnostics",
    "run_identity",
    "write_evidence",
]

# Written beside the logs as the machine-readable half of the same evidence, so
# a comparison reads figures rather than Markdown tables.
EVIDENCE_FILE_NAME = "profile.json"
# Refuse to publish an evidence file larger than this. It is a guard against a
# pathology rather than a budget: the summary lists a bounded number of tasks,
# so a document this size means something is wrong with the input.
EVIDENCE_SIZE_LIMIT = 4 * 1024 * 1024


def _readings(
    logs: cabc.Mapping[str, pathlib.Path],
    telemetry: TelemetryRead,
    trace: str | None,
) -> tuple[tuple[ScenarioReading, ...], tuple[str, ...]]:
    """Join logs to evidence from one read of scheduler telemetry.

    Returns
    -------
    tuple[tuple[ScenarioReading, ...], tuple[str, ...]]
        The readings the telemetry and logs establish, and the targets whose
        retained log exists but could not be read.
    """
    if not telemetry.is_usable:
        return (), ()
    records = scenario_records(telemetry.records, trace)
    targets = scenario_targets(telemetry.records, trace)
    selected = sorted(set(logs) | set(records) if targets is None else targets)
    texts = {target: log_text(logs.get(target)) for target in selected}
    readings = tuple(_reading(target, texts[target], records) for target in selected)
    return readings, tuple(target for target in selected if texts[target] is None)


@dataclasses.dataclass(frozen=True, slots=True)
class GateEvidence:
    """One run's retained timing evidence, whole.

    Attributes
    ----------
    readings
        One reading per scenario established by this run's evidence.
    run_seconds
        How long the scheduler held the gate, when its telemetry recorded it.
        This is the only figure that covers the whole run, and it is neither
        the sum of the scenarios -- which overlap under the worker bound -- nor
        any single scenario's process time.
    telemetry
        What reading the telemetry file established, so a missing figure can
        be reported as an absent, unreadable or unproven file.
    unreadable_logs
        The targets whose retained log exists but could not be read; their
        readings carry no task evidence.
    is_log_directory_listed
        Whether the log directory could be listed. When it could not, no
        retained log was read, and readings carry telemetry figures only.
    """

    readings: tuple[ScenarioReading, ...]
    run_seconds: float | None
    telemetry: TelemetryStatus
    unreadable_logs: tuple[str, ...] = ()
    is_log_directory_listed: bool = True


def collect_gate_evidence(
    log_directory: pathlib.Path, run_suffix: str | None = None
) -> GateEvidence:
    """Read the run's whole timing evidence out of its log directory.

    Parameters
    ----------
    log_directory
        The run's log directory.
    run_suffix
        The run suffix the caller resolved, or ``None`` to take the log
        directory's own name. It selects this run's telemetry records from a
        file that several runs append to.

    Returns
    -------
    GateEvidence
        The scenario readings and the scheduler's own run duration. Both are
        optional, because a run killed before the scheduler finished leaves
        logs without a closing record, and its evidence is still worth
        publishing.
    """
    trace = run_identity(log_directory, run_suffix)
    telemetry = read_telemetry(log_directory / TELEMETRY_FILE_NAME, trace)
    logs = retained_logs(log_directory)
    readings, unreadable_logs = _readings(logs or {}, telemetry, trace)
    return GateEvidence(
        readings=readings,
        run_seconds=run_seconds(telemetry.records, trace),
        telemetry=telemetry.status,
        unreadable_logs=unreadable_logs,
        is_log_directory_listed=logs is not None,
    )


def _reading(
    target: str,
    text: str | None,
    records: cabc.Mapping[str, ScenarioEvidence],
) -> ScenarioReading:
    """Pair one retained log's text with what telemetry recorded.

    Returns
    -------
    ScenarioReading
        The log's timings, the scenario's recorded outcome, and its process
        duration when telemetry carries one. The telemetry record is matched
        on the log's own name, because that name is the scheduled target the
        scheduler emitted the record under.
    """
    telemetry = records.get(target)
    outcome = None if telemetry is None else telemetry.outcome
    process_seconds = None if telemetry is None else telemetry.process_seconds
    return ScenarioReading(
        target=target,
        outcome=outcome,
        profile=parse_scenario_log(text or "", process_seconds=process_seconds),
    )


def _evidence(evidence: GateEvidence) -> dict[str, typ.Any]:
    """Return the machine-readable half of the run's timing evidence.

    Returns
    -------
    dict[str, Any]
        The run duration and the scenario readings, each as the shape
        :func:`~molecule_profile_serialization.profile_reading` defines, so a
        comparison reads the same document the summary was rendered from.
    """
    return {
        "run_seconds": evidence.run_seconds,
        "telemetry": str(evidence.telemetry),
        "unreadable_logs": list(evidence.unreadable_logs),
        "log_directory_listed": evidence.is_log_directory_listed,
        "scenarios": [
            {
                "target": reading.target,
                "outcome": reading.outcome,
                **profile_reading(reading.profile),
            }
            for reading in evidence.readings
        ],
    }


def write_evidence(directory: pathlib.Path, evidence: GateEvidence) -> str | None:
    """Write the machine-readable evidence beside the logs.

    Returns
    -------
    str | None
        ``None`` when the evidence was written, or a bounded description of
        why it was not. The caller reports it and continues: a reader can
        still use the human-readable summary.
    """
    document = json.dumps(_evidence(evidence), indent=2, sort_keys=True)
    if len(document) > EVIDENCE_SIZE_LIMIT:
        return f"evidence exceeds {EVIDENCE_SIZE_LIMIT} bytes"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / EVIDENCE_FILE_NAME).write_text(document + "\n", encoding="utf-8")
    except OSError as error:
        return f"evidence not written ({type(error).__name__})"
    return None


def read_diagnostics(evidence: GateEvidence) -> list[str]:
    """Describe the evidence that existed but could not be read.

    Returns
    -------
    list[str]
        One bounded line per read failure, empty when every file that existed
        was read. An absent telemetry file is not a failure: it is what a run
        killed before the scheduler started leaves.

    Examples
    --------
    >>> read_diagnostics(
    ...     GateEvidence((), None, TelemetryStatus.UNREADABLE, ("demo",))
    ... )
    ['telemetry unreadable: no log is attributed to this run', 'log unreadable: demo']
    """
    explanations = {
        TelemetryStatus.UNREADABLE: "telemetry unreadable",
        TelemetryStatus.UNPROVEN: "telemetry malformed without this run's trace",
    }
    diagnostics = (
        [f"{explanations[evidence.telemetry]}: no log is attributed to this run"]
        if evidence.telemetry in explanations
        else []
    )
    if not evidence.is_log_directory_listed:
        diagnostics.append("log directory unlistable: no retained log was read")
    diagnostics.extend(
        f"log unreadable: {target}" for target in evidence.unreadable_logs
    )
    return diagnostics


def _diagnostics_section(diagnostics: list[str]) -> str:
    """Render the read failures as a report section.

    Returns
    -------
    str
        A Markdown section listing each failure, or an empty string when every
        file that existed was read.
    """
    if not diagnostics:
        return ""
    bullets = [f"- {diagnostic}" for diagnostic in diagnostics]
    return "\n".join(["#### Evidence that could not be read", "", *bullets, ""])


def _parser() -> argparse.ArgumentParser:
    """Build the argument parser.

    Returns
    -------
    argparse.ArgumentParser
        The configured parser.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log-directory", required=True)
    parser.add_argument(
        "--run-suffix",
        default=None,
        help=(
            "The run's identity, as the gate was given it. Defaults to the "
            "log directory's own name, which the Makefile sets to the same "
            "suffix."
        ),
    )
    parser.add_argument("--summary", default=None, help="Step summary to append to.")
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Summarize one run's retained scenario timings.

    Returns
    -------
    int
        Zero, always. The summary describes evidence about a gate that the
        workflow has already run, so it must never replace that gate's exit
        status with one of its own -- a failed gate whose summary could not be
        rendered has to keep reporting its own failure.
    """
    arguments = _parser().parse_args(argv)
    directory = pathlib.Path(arguments.log_directory)
    evidence = collect_gate_evidence(directory, arguments.run_suffix)
    diagnostics = read_diagnostics(evidence)
    report = render_report(
        evidence.readings, run_seconds=evidence.run_seconds
    ) + _diagnostics_section(diagnostics)
    print(report)
    summary_failure = append_markdown_summary(arguments.summary, report)
    if summary_failure is not None:
        print(f"error: {summary_failure}", file=sys.stderr)
    for warning in diagnostics:
        print(f"warning: {warning}", file=sys.stderr)
    diagnostic = write_evidence(directory, evidence)
    if diagnostic is not None:
        print(f"error: {diagnostic}", file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover - module entry point
    raise SystemExit(main())
