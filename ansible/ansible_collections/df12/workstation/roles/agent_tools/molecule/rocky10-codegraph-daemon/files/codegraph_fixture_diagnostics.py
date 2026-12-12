"""Bounded guest evidence for a failed CodeGraph fixture observation.

The container is destroyed with the scenario, so whatever explains a failure
has to reach the CI log while it still exists. Nothing here may raise: gathering
evidence must not mask the failure it is meant to explain.
"""

from __future__ import annotations

import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - only its exception types.

from codegraph_fixture_processes import cgroup_for, engine_processes
from codegraph_fixture_procfs import process_start_ticks
from codegraph_fixture_support import START_EVENT, read_events
from codegraph_fixture_systemd import SERVICE, run_command

DIAGNOSTIC_JOURNAL_LINES = 20
DIAGNOSTIC_LINE_LIMIT = 300
# Each section keeps its first lines and a marker, so one flooding command
# cannot crowd out the sections after it; the report as a whole is also capped.
DIAGNOSTIC_SECTION_LINES = 40
DIAGNOSTIC_REPORT_LINES = 400
# How journald attributed each record: a stdout record that reaches journald
# after its unit stopped can lose its invocation ID.
DIAGNOSTIC_JOURNAL_FIELDS = (
    "_SYSTEMD_INVOCATION_ID,INVOCATION_ID,_PID,_STREAM_ID,__MONOTONIC_TIMESTAMP,MESSAGE"
)
# Attribution fields come first and the message last and short, so the line
# bound can only ever cut message text.
_ATTRIBUTION_ORDER = (
    "_SYSTEMD_INVOCATION_ID",
    "INVOCATION_ID",
    "_PID",
    "_STREAM_ID",
    "__MONOTONIC_TIMESTAMP",
)
_MESSAGE_PREVIEW = 80
DIAGNOSTIC_PROPERTIES = (
    "InvocationID,MainPID,ActiveState,SubState,Result,ExecMainStatus,NRestarts"
)

# Procfs readers raise more than OSError on a half-written or foreign entry:
# RuntimeError (no unified cgroup line), ValueError and IndexError (stat shape).
_PROCFS_ERRORS = (OSError, RuntimeError, ValueError, IndexError)


def _clip(text: str) -> str:
    """Bound one diagnostic line.

    Returns
    -------
    str
        The line, truncated to the diagnostic limit.
    """
    return text if len(text) <= DIAGNOSTIC_LINE_LIMIT else text[:DIAGNOSTIC_LINE_LIMIT]


def _indented(lines: list[str]) -> list[str]:
    """Clip, cap and indent one section's lines, whatever produced them.

    Every line that can carry externally derived text (tool output, error
    messages, procfs details) passes through here, so none escapes the bound.

    Returns
    -------
    list[str]
        At most ``DIAGNOSTIC_SECTION_LINES`` lines, each clipped and indented
        under its section, then a marker when any were omitted.
    """
    kept = [f"  {_clip(line)}" for line in lines[:DIAGNOSTIC_SECTION_LINES]]
    omitted = len(lines) - len(kept)
    return kept + ([f"  <{omitted} more lines omitted>"] if omitted > 0 else [])


def _capped_report(sections: list[str]) -> str:
    """Join the report, cutting it at the report-wide line bound.

    Returns
    -------
    str
        The report, ending in a marker when it was cut.
    """
    if len(sections) <= DIAGNOSTIC_REPORT_LINES:
        return "\n".join(sections)
    kept = sections[: DIAGNOSTIC_REPORT_LINES - 1]
    omitted = len(sections) - len(kept)
    return "\n".join([*kept, f"<diagnostics truncated: {omitted} more lines>"])


def _command_lines(argv: list[str]) -> list[str]:
    """Run a diagnostic command; report its failure instead of raising.

    Returns
    -------
    list[str]
        Bounded output lines, or one line describing the failure.
    """
    try:
        result = run_command(argv, check=False)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        return [f"<{argv[0]} failed: {error}>"]
    lines = result.stdout.decode(errors="replace").splitlines()
    if result.returncode != 0:
        error = result.stderr.decode(errors="replace").strip() or "no stderr"
        return [f"<{argv[0]} exited with status {result.returncode}: {error}>", *lines]
    return lines or [f"<{argv[0]} printed nothing>"]


def _compact_record(raw: str) -> str:
    """Reduce one JSON journal record to its attribution fields and a preview.

    Returns
    -------
    str
        A short line with the invocation IDs and PID first; the raw text if it
        is not a JSON object.
    """
    try:
        record = json.loads(raw)
        parts = [f"{name}={record.get(name)}" for name in _ATTRIBUTION_ORDER]
        message = str(record.get("MESSAGE"))[:_MESSAGE_PREVIEW]
    except (ValueError, AttributeError):
        return raw
    return " ".join([*parts, f"MESSAGE={message!r}"])


def _attribution_lines(argv: list[str]) -> list[str]:
    """Run the structured journal query and compact each record.

    Returns
    -------
    list[str]
        One compact line per record, or the command's failure line.
    """
    return [_compact_record(line) for line in _command_lines(argv)]


def _process_scan_lines() -> list[str]:
    """Describe each engine-looking process by PID, start time and cgroup.

    Returns
    -------
    list[str]
        One line per process, or a note that none was found.
    """
    lines = []
    for pid in sorted(engine_processes()):
        try:
            detail = f"start={process_start_ticks(pid)} cgroup={cgroup_for(pid)}"
        except _PROCFS_ERRORS as error:
            detail = f"unreadable: {error}"
        lines.append(f"pid {pid}: {detail}")
    return lines or ["<no engine process found>"]


def diagnostics(units: tuple[str, ...] = (SERVICE,)) -> str:
    """Collect bounded guest evidence for a failed observation.

    Never raises: evidence gathering must not mask the failure it explains.

    Returns
    -------
    str
        Unit properties, the journal tail, and the engine process scan.
    """
    sections = ["[diagnostics]"]
    for unit in units:
        sections.append(f"unit {unit}:")
        sections.extend(
            _indented(
                _command_lines([
                    "systemctl",
                    "--system",
                    "show",
                    unit,
                    f"--property={DIAGNOSTIC_PROPERTIES}",
                ])
            )
        )
        sections.append(f"journal tail for {unit}:")
        sections.extend(
            _indented(
                _command_lines([
                    "journalctl",
                    "--system",
                    "-u",
                    unit,
                    "-n",
                    str(DIAGNOSTIC_JOURNAL_LINES),
                    "--no-pager",
                    "--output=short-precise",
                ])
            )
        )
        sections.append(f"journal attribution for {unit}:")
        sections.extend(
            _indented(
                _attribution_lines([
                    "journalctl",
                    "--system",
                    "-u",
                    unit,
                    "-n",
                    str(DIAGNOSTIC_JOURNAL_LINES),
                    "--no-pager",
                    "--output=json",
                    f"--output-fields={DIAGNOSTIC_JOURNAL_FIELDS}",
                ])
            )
        )
    sections.append("engine process scan:")
    try:
        sections.extend(_indented(_process_scan_lines()))
    except _PROCFS_ERRORS as error:
        sections.extend(_indented([f"<scan failed: {error}>"]))
    sections.append(_clip(f"recent start events: {recent_start_events()}"))
    return _capped_report(sections)


def recent_start_events() -> str:
    """Summarize the last start events for the diagnostics.

    Returns
    -------
    str
        The most recent start-event PIDs as JSON.
    """
    try:
        starts = [e for e in read_events() if e.get("event") == START_EVENT][-3:]
    except (OSError, ValueError, AttributeError) as error:
        return f"<unreadable: {error}>"
    return _clip(json.dumps([{"pid": e.get("pid")} for e in starts]))
