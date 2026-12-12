"""Read and attribute the CodeGraph liveness unit's journal records.

Two concerns live here, apart from the retry policy in
``codegraph_fixture_liveness``: running ``journalctl`` so that a failed query
is never mistaken for an empty one, and deciding whether a unit record belongs
to one run of the oneshot.

Attribution is deliberately strict. A record naming this run's invocation (in
every field that names one) belongs to it. A record naming any other
invocation, or two that disagree, never does. A record naming none is accepted
only when it came from the run's own process, below. This is a defensive
fallback for a record that reaches the journal without its invocation ID;
whether that happened in an observed CI miss is a hypothesis, not a finding.

"Its own process" is the run's ``ExecMainPID`` *and* a monotonic timestamp no
earlier than the run's start, checked on every accepted record, on a stream that
has an ID and is not another invocation's. That narrows but does not prove who
wrote a record: a PID can be reused, so the caller must also establish from the
scenario's run history (``codegraph_fixture_history``) that no earlier run had
this PID before admitting any unattributed record.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import typing as typ

from codegraph_fixture_systemd import runtime_environment

if typ.TYPE_CHECKING:
    import collections.abc as cabc

LIVENESS_UNIT = "codegraph-engine-liveness.service"
OUTCOME_MARKER = "outcome="
STDERR_LIMIT = 300
INVOCATION_FIELDS = ("_SYSTEMD_INVOCATION_ID", "INVOCATION_ID")


class JournalQueryError(RuntimeError):
    """``journalctl`` ran but failed, which is not the same as finding nothing."""


@dataclasses.dataclass(frozen=True, slots=True)
class RunFacts:
    """What systemd records about one run of the liveness oneshot."""

    main_pid: int
    started_monotonic_usec: int


@dataclasses.dataclass(frozen=True, slots=True)
class Outcome:
    """One accepted outcome line and the ``_PID`` its record names, if any.

    ``entry`` identifies the journal entry and the line's place in it, so the
    same entry read by two queries is recognized as one line.
    """

    line: str
    pid: str | None
    entry: str


def query_journal(argv: list[str], timeout_seconds: float) -> str:
    """Run journalctl for at most *timeout_seconds* and return stdout.

    Returns
    -------
    str
        Decoded standard output of a successful query (possibly empty).

    Raises
    ------
    JournalQueryError
        If journalctl exits nonzero; the message carries bounded stderr.
    """
    command = ["journalctl", "--system", "--no-pager", *argv]
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell; PATH lookup lets the scenario substitute journalctl.
        command,
        capture_output=True,
        check=False,
        env=runtime_environment(),
        timeout=timeout_seconds,
        shell=False,
    )
    if result.returncode != 0:
        stderr = result.stderr.decode(errors="replace").strip()[:STDERR_LIMIT]
        message = f"journalctl exited {result.returncode}: {stderr}"
        raise JournalQueryError(message)
    return result.stdout.decode(errors="replace")


def outcome_lines(text: str) -> list[str]:
    """Keep the lines that carry the liveness outcome marker.

    Returns
    -------
    list[str]
        Lines containing ``outcome=``.
    """
    return [line for line in text.splitlines() if OUTCOME_MARKER in line]


def _message_text(message: object) -> str:
    """Normalize a journal MESSAGE, which journald may encode as a byte list.

    Returns
    -------
    str
        The message text, or empty for an unusable value.
    """
    if isinstance(message, list):
        return bytes(int(byte) for byte in message).decode(errors="replace")
    return message if isinstance(message, str) else ""


def _is_from_run_process(record: dict[str, object], facts: RunFacts) -> bool:
    """Check a record's PID and monotonic time against the run's.

    Returns
    -------
    bool
        True when the record came from the run's process, no earlier than its
        start; false when the PID differs or the timestamp is absent or older.
    """
    stamp = str(record.get("__MONOTONIC_TIMESTAMP", ""))
    return (
        record.get("_PID") == str(facts.main_pid)
        and stamp.isdigit()
        and int(stamp) >= facts.started_monotonic_usec
    )


def _named_invocations(record: dict[str, object]) -> set[object]:
    """Collect the invocation IDs a record names in any field.

    Returns
    -------
    set[object]
        Zero, one or two distinct values.
    """
    return {record.get(field) for field in INVOCATION_FIELDS} - {None}


def _parse_records(text: str) -> list[tuple[str | None, dict[str, object]]]:
    """Parse JSON journal lines, dropping any that are not records.

    Returns
    -------
    list[tuple[str or None, dict[str, object]]]
        Each record with its ``_STREAM_ID``, or ``None`` when it has none.
    """
    records: list[tuple[str | None, dict[str, object]]] = []
    for raw in text.splitlines():
        try:
            record = json.loads(raw)
            stream = record.get("_STREAM_ID")
        except (ValueError, AttributeError):
            continue
        records.append((str(stream) if stream else None, record))
    return records


def _streams_where(
    records: list[tuple[str | None, dict[str, object]]],
    is_wanted: cabc.Callable[[dict[str, object]], bool],
) -> set[str]:
    """Collect the stream IDs of the records that satisfy *is_wanted*.

    Returns
    -------
    set[str]
        Stream IDs; a record without one contributes nothing.
    """
    return {stream for stream, record in records if stream and is_wanted(record)}


def _unattributed_streams(
    records: list[tuple[str | None, dict[str, object]]],
    invocation_id: str,
    facts: RunFacts | None,
) -> set[str]:
    """Pick the streams whose unattributed records may be this run's.

    A stream seen under another invocation is never this run's. A stream that
    carried this run's ID is the run's own, and the only one admitted. With no
    such witness, exactly one stream holding a record from the run's process
    is admitted; several are ambiguous, so none is.

    Returns
    -------
    set[str]
        Stream keys that may hold the run's unattributed records.
    """
    if facts is None:
        return set()
    foreign = _streams_where(
        records, lambda r: bool(_named_invocations(r) - {invocation_id})
    )
    own = _streams_where(records, lambda r: _named_invocations(r) == {invocation_id})
    if own - foreign:
        return own - foreign
    candidates = _streams_where(
        records, lambda r: not _named_invocations(r) and _is_from_run_process(r, facts)
    )
    candidates -= foreign
    return candidates if len(candidates) == 1 else set()


def _is_this_runs(
    stream: str | None,
    record: dict[str, object],
    run: tuple[str, RunFacts | None, set[str]],
) -> bool:
    """Decide one record, on its own fields and its stream's admission.

    Returns
    -------
    bool
        True for a record naming only this run; for an unattributed one, true
        only when it has an admitted stream and itself came from the run's
        process no earlier than its start.
    """
    invocation_id, facts, streams = run
    named = _named_invocations(record)
    if named:
        return named == {invocation_id}
    return bool(
        stream in streams and facts is not None and _is_from_run_process(record, facts)
    )


def _entry_identity(record: dict[str, object]) -> str:
    """Name a journal entry stably across queries.

    Returns
    -------
    str
        Its ``__CURSOR``, or failing that its whole content in canonical form.
    """
    cursor = record.get("__CURSOR")
    if isinstance(cursor, str) and cursor:
        return f"cursor:{cursor}"
    return "record:" + json.dumps(record, sort_keys=True, default=str)


def _record_outcomes(record: dict[str, object]) -> list[Outcome]:
    """Turn one accepted record into its outcome lines.

    Returns
    -------
    list[Outcome]
        Each outcome line with the record's ``_PID`` and entry identity.
    """
    pid = record.get("_PID")
    identity = _entry_identity(record)
    lines = outcome_lines(_message_text(record.get("MESSAGE")))
    return [
        Outcome(line, None if pid is None else str(pid), f"{identity}#{index}")
        for index, line in enumerate(lines)
    ]


def merge_outcomes(*groups: list[Outcome]) -> list[Outcome]:
    """Combine outcome lines from several queries, counting each entry once.

    Returns
    -------
    list[Outcome]
        The lines in first-seen order, without a second copy of any entry.
    """
    seen: set[str] = set()
    merged: list[Outcome] = []
    for outcome in (outcome for group in groups for outcome in group):
        if outcome.entry not in seen:
            seen.add(outcome.entry)
            merged.append(outcome)
    return merged


def structured_outcomes(
    invocation_id: str, text: str, facts: RunFacts | None
) -> list[Outcome]:
    """Keep this run's outcome lines, with their ``_PID``, from JSON records.

    A record naming an invocation counts only when every field it names is the
    run's ID. An unattributed record counts only on an admitted stream, and
    only if it also passes the process and time checks itself.

    Returns
    -------
    list[Outcome]
        Outcome lines of exactly this run, each with its record's ``_PID``.
    """
    records = _parse_records(text)
    run = (invocation_id, facts, _unattributed_streams(records, invocation_id, facts))
    outcomes: list[Outcome] = []
    for stream, record in records:
        if _is_this_runs(stream, record, run):
            outcomes.extend(_record_outcomes(record))
    return outcomes


def _positive_int(text: str) -> int | None:
    """Read a decimal string as a positive integer.

    Returns
    -------
    int or None
        The value, or ``None`` for anything not a positive decimal number.
    """
    return int(text) if text.isdigit() and int(text) > 0 else None


def systemd_run_facts(invocation_id: str, timeout_seconds: float) -> RunFacts | None:
    """Read the liveness unit's ExecMainPID and start time for one run.

    Returns
    -------
    RunFacts or None
        The facts, or ``None`` when the unit has since started another run or
        reports no process.
    """
    command = [
        "systemctl",
        "--system",
        "show",
        LIVENESS_UNIT,
        "--property=InvocationID,ExecMainPID,ExecMainStartTimestampMonotonic",
    ]
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell; PATH lookup lets the scenario substitute systemctl.
        command,
        capture_output=True,
        check=False,
        env=runtime_environment(),
        timeout=timeout_seconds,
        shell=False,
    )
    shown = dict(
        line.split("=", 1)
        for line in result.stdout.decode(errors="replace").splitlines()
        if "=" in line
    )
    pid = _positive_int(shown.get("ExecMainPID", ""))
    started = _positive_int(shown.get("ExecMainStartTimestampMonotonic", ""))
    if shown.get("InvocationID") != invocation_id:
        return None
    return None if pid is None or started is None else RunFacts(pid, started)


def systemd_timer_state(
    timer: str, properties: tuple[str, ...], timeout_seconds: float
) -> str:
    """Show selected properties of a timer unit.

    Returns
    -------
    str
        ``KEY=VALUE`` lines as ``systemctl show`` prints them.
    """
    command = [
        "systemctl",
        "--system",
        "show",
        timer,
        f"--property={','.join(properties)}",
    ]
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell; PATH lookup lets the scenario substitute systemctl.
        command,
        capture_output=True,
        check=False,
        env=runtime_environment(),
        timeout=timeout_seconds,
        shell=False,
    )
    return result.stdout.decode(errors="replace")
