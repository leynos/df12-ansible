"""Report run progress to the operator-facing streams.

Results print in scheduled target order, so two runs over the same target list
produce the same summary regardless of the order in which scenarios actually
finished. A failing run adds the retained tail of the first failing scenario
log, which is the part an operator needs without opening the file.
"""

import re

from molecule_scenario_outcomes import _ScenarioResult
from molecule_scenario_policy import RunnerConfig
from molecule_scenario_protocols import SchedulerRuntime

FAILURE_TAIL_LINES = 20
FAILURE_CONTEXT_BEFORE_LINES = 10
FAILURE_CONTEXT_AFTER_LINES = 10
_FAILURE_STATUSES = frozenset({"FAIL", "CLEANUP-FAIL"})
_EXPLICIT_CLEANUP_PREFIX = "Explicit cleanup:"
# A task failure names the cause. Molecule's play recap and its CRITICAL
# summary follow it and only restate that something failed, so they rank lower
# and cannot displace it.
_FAILURE_MARKERS = (
    (
        3,
        re.compile(r"(?:fatal:|failed!|unreachable!|failed:)", re.IGNORECASE),
    ),
    (2, re.compile(r"\b(?:failed|unreachable)=\d*[1-9]\d*\b", re.IGNORECASE)),
    (2, re.compile(r"\bcritical\b", re.IGNORECASE)),
    (1, re.compile(r"\berror\b", re.IGNORECASE)),
)


def _summary_row(target: str, result: _ScenarioResult) -> str:
    """Return the fixed-width summary row printed for one scenario.

    Returns
    -------
    str
        Status, target, duration, and retained log path for *target*.
    """
    duration = "-" if result.duration is None else f"{result.duration:.1f}s"
    return f"{result.status:<6} {target:<42} {duration:>8}  {result.log_path}"


def _first_failure(results: dict[str, _ScenarioResult]) -> _ScenarioResult | None:
    """Return the first scenario result that reports a failure.

    Returns
    -------
    _ScenarioResult | None
        The first failing result, or ``None`` when every scenario passed.
    """
    return next(
        (result for result in results.values() if result.status in _FAILURE_STATUSES),
        None,
    )


def _read_failure_log(
    runtime: SchedulerRuntime, result: _ScenarioResult
) -> tuple[list[str] | None, str | None]:
    """Read the retained failure log once without masking the scenario result.

    Returns
    -------
    tuple[list[str] | None, str | None]
        Split log lines and no diagnostic when the log is readable; otherwise,
        ``None`` and a bounded diagnostic naming the read failure kind.
    """
    try:
        return runtime.logs.read_log(result.log_path).splitlines(), None
    except OSError as error:
        return None, f"unavailable ({type(error).__name__})"


def _primary_output_end(lines: list[str]) -> int:
    """Return the index where scheduler-owned cleanup output begins.

    Returns
    -------
    int
        The exclusive end of primary scenario output.
    """
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].startswith(_EXPLICIT_CLEANUP_PREFIX):
            return index
    return len(lines)


def _marker_rank(line: str) -> int:
    """Return the highest diagnostic rank matched by one retained-log line.

    Returns
    -------
    int
        Zero when *line* has no marker, otherwise its highest marker rank.
    """
    return max(
        (rank for rank, marker in _FAILURE_MARKERS if marker.search(line)),
        default=0,
    )


def _last_highest_rank_marker(lines: list[str], output_end: int) -> int | None:
    """Select the last marker among the most diagnostic retained-log lines.

    Returns
    -------
    int | None
        The selected zero-based line index, or ``None`` when no marker matches.
    """
    marker_index = None
    highest_rank = 0
    for index, line in enumerate(lines[:output_end]):
        rank = _marker_rank(line)
        if rank and rank >= highest_rank:
            marker_index = index
            highest_rank = rank
    return marker_index


def _failure_context(lines: list[str]) -> tuple[int, list[str]] | None:
    """Return the highest-value final failure marker and bounded context.

    The scheduler appends an explicit cleanup command only after the scenario
    process has failed. Markers in that cleanup's output must not displace the
    scenario failure that an operator needs to diagnose.

    Returns
    -------
    tuple[int, list[str]] | None
        One-based marker line number and its bounded context, or ``None`` when
        the retained log contains no recognised failure marker.
    """
    cleanup_start = _primary_output_end(lines)
    marker_index = _last_highest_rank_marker(lines, cleanup_start)
    if marker_index is None:
        return None
    context_start = max(marker_index - FAILURE_CONTEXT_BEFORE_LINES, 0)
    context_end = min(
        marker_index + FAILURE_CONTEXT_AFTER_LINES + 1,
        cleanup_start,
    )
    return marker_index + 1, lines[context_start:context_end]


def _print_failure_diagnostics(
    runtime: SchedulerRuntime, result: _ScenarioResult
) -> None:
    """Print bounded failure context and the retained tail for one failed log.

    Notes
    -----
    A log can be missing or unreadable - the scenario may have failed before
    its sink was opened, or the file may have gone between the run and the
    summary. Reporting survives that, because the scenario's own status is
    what decides the exit code and a read failure must not mask it.
    """
    lines, read_diagnostic = _read_failure_log(runtime, result)
    if lines is None:
        runtime.report.line(
            f"\nFailure context from {result.log_path}: {read_diagnostic}"
        )
        runtime.report.line(
            f"\nLast {FAILURE_TAIL_LINES} lines from {result.log_path}:"
        )
        runtime.report.line(read_diagnostic or "unavailable")
        return

    context = _failure_context(lines)
    if context is None:
        runtime.report.line(
            f"\nNo recognised failure marker in {result.log_path}; "
            "showing final tail only."
        )
    else:
        marker_line, context_lines = context
        runtime.report.line(
            f"\nFailure context around line {marker_line} from {result.log_path}:"
        )
        runtime.report.line("\n".join(context_lines))
    runtime.report.line(f"\nLast {FAILURE_TAIL_LINES} lines from {result.log_path}:")
    runtime.report.line("\n".join(lines[-FAILURE_TAIL_LINES:]))


def _print_summary(
    runtime: SchedulerRuntime,
    config: RunnerConfig,
    results: dict[str, _ScenarioResult],
) -> None:
    """Print results in stable scenario order and tail the first failure."""
    runtime.report.line("\nMolecule scenario summary")
    for target in config.targets:
        runtime.report.line(_summary_row(target, results[target]))
    first_failure = _first_failure(results)
    if first_failure is not None:
        _print_failure_diagnostics(runtime, first_failure)
