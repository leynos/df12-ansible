#!/usr/bin/env python3
"""Reduce a run's `podman` trace to the figures a mount decision needs.

What a decision needs from the trace is narrow: how many mounts were attempted,
how many of those failed, which direction carried each copy, how long each
operation took, and how many resource readings bracket the run. Each record
carries the scenario's instance suffix, so the same reduction answers those
questions per scenario as well as in total.

The trace's vocabulary and parsing live in :mod:`podman_trace_records`, and
the counts themselves in :mod:`podman_operation_counts`; this module is the
reduction, its two summaries, and the command line that runs both. A trace
nobody armed is reported as disabled and succeeds; one that was armed and
recorded nothing fails, because that is what an unwritable trace looks like
from here. Unreadable readings are named under ``samples_error``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import typing as typ
from pathlib import Path

from ci_resource_samples import Sample, SamplerError, load_samples
from podman_operation_counts import OperationCounts, counts_for
from podman_operation_report import as_json, table
from podman_trace_records import TraceError, TraceRecord, load_trace

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "REPORT_NAME",
    "SUMMARY_NAME",
    "TRACE_NAME",
    "OperationCounts",
    "TraceError",
    "TraceRecord",
    "load_trace",
    "main",
    "report",
    "summarise",
    "table",
    "write_report",
]

TRACE_NAME: typ.Final = "podman-operations.jsonl"
SUMMARY_NAME: typ.Final = "podman-operations-summary.json"
REPORT_NAME: typ.Final = "podman-operations-summary.md"
SAMPLES_NAME: typ.Final = "resource-samples.jsonl"
DIRECTORY_ENV: typ.Final = "MOLECULE_LOG_DIRECTORY"
TRACE_ENV: typ.Final = "PODMAN_TRACE_FILE"
SUMMARY_ENV: typ.Final = "GITHUB_STEP_SUMMARY"
TRACE_DISABLED: typ.Final = "trace disabled (no podman operations were recorded)"
SAMPLES_MALFORMED: typ.Final = "malformed"  # why the readings were unreadable
# A reading that exists but cannot be opened is a different failure from a
# reading that parses wrongly, and the two need separate tokens: only the
# second is about the file's contents, and a reader deciding whether the
# sampler or the summary is at fault needs to tell them apart.
SAMPLES_UNREADABLE: typ.Final = "unreadable"
TRACE_ARMED_EMPTY: typ.Final = "podman operations: armed but recorded nothing"
TRACE_ENABLED_ENV: typ.Final = "PODMAN_TRACE_ENABLED"


def _read_samples(path: Path) -> tuple[list[Sample], str | None]:
    """Read the resource readings, naming a file that cannot be read.

    An unreadable file must not withhold the operation counts, so the readings
    come back either way; an absent file is a legitimate zero-sample window.

    Returns
    -------
    tuple[list[Sample], str | None]
        The readings, and why they are absent when they could not be read.

    Notes
    -----
    ``OSError`` is caught beside :class:`SamplerError` because the file can
    exist and still not open. Letting that escape would abort the command
    before it wrote the operation counts, which are the measurement the
    readings only contextualize.
    """
    if not path.exists():
        return [], None
    try:
        return load_samples(path), None
    except SamplerError:
        return [], SAMPLES_MALFORMED
    except OSError:
        return [], SAMPLES_UNREADABLE


def _span(samples: cabc.Sequence[Sample]) -> dict[str, object]:
    """Describe the readings' window: how many, and the seconds they spanned.

    Returns
    -------
    dict[str, object]
        The sample count and the span in seconds, or ``None`` with no readings.
    """
    if not samples:
        return {"resource_samples": 0, "gate_span_seconds": None}
    return {
        "resource_samples": len(samples),
        "gate_span_seconds": round(samples[-1].monotonic - samples[0].monotonic, 1),
    }


def summarise(
    records: cabc.Sequence[TraceRecord],
    samples: cabc.Sequence[Sample] = (),
    *,
    samples_error: str | None = None,
    armed: bool = True,
) -> dict[str, object]:
    """Reduce a run's trace and resource readings to the decision's figures.

    Parameters
    ----------
    records
        Every recorded call.
    samples
        The run's resource readings, used for the bracketing window only.
    samples_error
        The token naming why the readings could not be read, or ``None`` when
        they were read or were never taken.
    armed
        Whether the run declared the trace enabled, which decides how an empty
        trace reads: an armed trace that recorded nothing contradicts itself,
        while an unarmed one is a legitimate run.

    Returns
    -------
    dict[str, object]
        The total breakdown, one breakdown per scenario, the resource window,
        whether the trace was armed, and why the readings were unreadable. A
        run with no records reports ``trace_disabled`` rather than zeroes.
    """
    by_scenario: dict[str, list[TraceRecord]] = {}
    for row in records:
        by_scenario.setdefault(row.scenario, []).append(row)
    return {
        "total": as_json(counts_for(records)),
        "scenarios": {
            scenario: as_json(counts_for(group))
            for scenario, group in sorted(by_scenario.items())
        },
        **_span(samples),
        "samples_error": samples_error,
        "trace_armed": armed,
        "trace_disabled": not records,
    }


def report(
    trace_path: Path,
    samples_path: Path,
    directory: Path,
    *,
    armed: bool = True,
) -> dict[str, object]:
    """Reduce a run's evidence, writing both summaries into its log directory.

    Parameters
    ----------
    trace_path
        The trace file the wrapper appends to. Absence is handled here rather
        than in :func:`load_trace`, because an absent file is a run with the
        trace off and a *present* but unreadable one is a failure.
    samples_path
        The resource readings file the run's sampler writes.
    directory
        The directory both summaries are written into.
    armed
        Whether the run declared the trace enabled, so a reader can tell a
        trace nobody armed from one that recorded nothing.

    Returns
    -------
    dict[str, object]
        The summary that was written.

    Raises
    ------
    TraceError
        When the trace exists but cannot be read as a trace.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by load_trace.
    records = load_trace(trace_path) if trace_path.exists() else []
    samples, samples_error = _read_samples(samples_path)
    summary = summarise(records, samples, samples_error=samples_error, armed=armed)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / SUMMARY_NAME).write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (directory / REPORT_NAME).write_text(table(summary) + "\n", encoding="utf-8")
    return summary


def write_report(summary: cabc.Mapping[str, object], destination: str | None) -> None:
    """Append the table to the runner's step summary, when one is named.

    A disabled trace writes the sentence instead: a table of zeroes would read
    as a measurement that found nothing rather than as one never taken.
    """
    if not destination:
        return
    with Path(destination).open("a", encoding="utf-8") as handle:
        handle.write("### Podman operations\n\n")
        handle.write(
            f"{TRACE_DISABLED}\n" if summary["trace_disabled"] else table(summary)
        )
        handle.write("\n")


def _parser() -> argparse.ArgumentParser:
    """Build the argument parser, defaulting each value from the job's environment.

    Returns
    -------
    argparse.ArgumentParser
        The parser, whose defaults read the environment so a workflow step
        needs no argument at all.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default=os.environ.get(DIRECTORY_ENV) or None)
    parser.add_argument("--trace", default=os.environ.get(TRACE_ENV) or None)
    parser.add_argument("--samples", default=None)
    parser.add_argument("--summary", default=os.environ.get(SUMMARY_ENV) or None)
    parser.add_argument(
        "--trace-armed",
        action=argparse.BooleanOptionalAction,
        default=os.environ.get(TRACE_ENABLED_ENV) == "true",
        help=f"whether the run armed the trace (default: {TRACE_ENABLED_ENV})",
    )
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Summarise a run's Podman trace, reporting a disabled trace plainly.

    Parameters
    ----------
    argv
        Optional ``--directory``, ``--trace``, ``--samples``, ``--summary`` and
        ``--trace-armed``/``--no-trace-armed``, each falling back to the
        environment the job declares, so a step needs no argument.

    Returns
    -------
    int
        The process exit status. Non-zero when the trace cannot be read or was
        armed yet recorded nothing; zero when it was never armed, and for
        readings that could not be read, which are warned about instead.
    """
    arguments = _parser().parse_args(argv)
    if not arguments.directory:
        print(TRACE_DISABLED)
        return 0
    directory = Path(arguments.directory)
    try:
        summary = report(
            Path(arguments.trace) if arguments.trace else directory / TRACE_NAME,
            Path(arguments.samples) if arguments.samples else directory / SAMPLES_NAME,
            directory,
            armed=arguments.trace_armed,
        )
    except TraceError as error:
        print(f"podman operations: {error}", file=sys.stderr)
        return 1
    # Unreadable readings are a warning, not a failure: the operation counts
    # are still the run's own, and withholding them would lose the figures the
    # run was armed to collect.
    if summary["samples_error"] is not None:
        print(f"podman operations: samples {summary['samples_error']}", file=sys.stderr)
    if summary["trace_armed"] and summary["trace_disabled"]:
        print(TRACE_ARMED_EMPTY, file=sys.stderr)
        return 1
    print(TRACE_DISABLED if summary["trace_disabled"] else table(summary))
    write_report(summary, arguments.summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
