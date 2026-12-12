"""The scenario's ledger of liveness runs, and what it says about PIDs.

``liveness_run.yml`` appends ``INVOCATION PID`` (the run's ``InvocationID`` and
``ExecMainPID``) to a guest-side file after every run it starts. The unit's PID
can be trusted to name one run only if no earlier run used it, which the ledger
answers, provided it is complete. Completeness is enforced from two independent
sources rather than inferred from timing:

- the liveness timer, which the scenario stops before the first run, must be
  inactive at read time and, before the first run, must never have triggered; and
- PID 1's own "Starting" records for the unit (``MESSAGE_ID`` of a unit start
  job, from ``_PID=1``) must match the ledger one for one, each naming an
  invocation the ledger lists.

Limit: a start that left no PID 1 record (for example one rotated out of the
journal) cannot be seen, and neither can a start in a different boot.
"""

from __future__ import annotations

import collections
import dataclasses
import json
import os
import pathlib
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

HISTORY_ENV = "CODEGRAPH_FIXTURE_LIVENESS_HISTORY"
DEFAULT_HISTORY = "/var/lib/codegraph-fixture/liveness-runs"
LIVENESS_UNIT = "codegraph-engine-liveness.service"
LIVENESS_TIMER = "codegraph-engine-liveness.timer"
# SD_MESSAGE_UNIT_STARTING: PID 1 logs one for every start job of a unit.
START_MESSAGE_ID = "7d4958e842da4a758f6c1cdc7b36dcc5"
START_QUERY = [
    "_PID=1",
    f"MESSAGE_ID={START_MESSAGE_ID}",
    f"UNIT={LIVENESS_UNIT}",
    "--output=json",
]
TIMER_PROPERTIES = (
    "ActiveState",
    "LastTriggerUSec",
    "LastTriggerUSecMonotonic",
    "NextElapseUSecRealtime",
    "NextElapseUSecMonotonic",
)
_TRIGGER_PROPERTIES = ("LastTriggerUSec", "LastTriggerUSecMonotonic")
_UNSET = ("", "0", "n/a")

type History = list[tuple[str, int]]


@dataclasses.dataclass(frozen=True, slots=True)
class Ownership:
    """The three sources that establish a PID names one run: all lazy and bounded."""

    history: cabc.Callable[[], History | None]
    start_records: cabc.Callable[[float], str]
    timer_state: cabc.Callable[[float], str]


def history_path() -> pathlib.Path:
    """Locate the ledger, honouring the override the tests use.

    Returns
    -------
    pathlib.Path
        The ledger's path.
    """
    return pathlib.Path(os.environ.get(HISTORY_ENV, DEFAULT_HISTORY))


def read_history(path: pathlib.Path | None = None) -> History | None:
    """Read the ledger; one malformed line makes all of it untrustworthy.

    Returns
    -------
    list[tuple[str, int]] or None
        ``(invocation, pid)`` pairs, or ``None`` when the file is missing,
        unreadable or malformed.
    """
    try:
        text = (path or history_path()).read_text(encoding="utf-8")
        pairs = [line.split() for line in text.splitlines() if line.strip()]
        return [(invocation, int(pid)) for invocation, pid in pairs]
    except (OSError, ValueError):
        return None


def pid_ownership_problem(
    history: History | None, invocation_id: str, pid: int
) -> str | None:
    """Say why *pid* cannot be attributed to this run alone, if it cannot.

    Returns
    -------
    str or None
        A reason, or ``None`` when the ledger lists this run once with this PID
        and no other run with it.
    """
    if history is None:
        return "the run history is missing or unreadable"
    own = [entry for entry in history if entry[0] == invocation_id]
    if own != [(invocation_id, pid)]:
        return f"this run is not listed exactly once with PID {pid}: {own!r}"
    others = [entry[0] for entry in history if entry[1] == pid and entry != own[0]]
    if others:
        return f"PID {pid} was also used by earlier run(s) {others}"
    return None


def _timer_values(shown: str) -> tuple[dict[str, str], str | None]:
    """Parse ``systemctl show`` output for the timer, naming any missing property.

    Returns
    -------
    tuple[dict[str, str], str or None]
        The values and a reason when a required property is absent.
    """
    values = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
    missing = [name for name in TIMER_PROPERTIES if name not in values]
    return values, (f"the timer state lacks {missing}" if missing else None)


def timer_problem(shown: str) -> str | None:
    """Say why the liveness timer may start the unit while it is read, if it may.

    Only ``ActiveState`` is judged. ``LastTriggerUSec`` is not: the guest showed
    a stopped timer's value empty before the first run and set after a manual
    start of the service, and systemd keeps the last ``NextElapse*`` on a stop,
    so neither tells a timer firing from the fixture starting the unit. Earlier
    starts of any origin are caught by PID 1's start records instead.

    Returns
    -------
    str or None
        A reason, or ``None`` when the timer is inactive.
    """
    values, missing = _timer_values(shown)
    if missing:
        return missing
    state = values["ActiveState"]
    return None if state == "inactive" else f"the timer is {state}, so it can fire"


def timer_baseline_problem(shown: str) -> str | None:
    """Say why the timer cannot be shown never to have fired before the first run.

    Returns
    -------
    str or None
        A reason when the timer is not inactive or has any recorded trigger;
        ``None`` for an inactive timer that never fired. Valid only before the
        fixture's first start of the unit.
    """
    if problem := timer_problem(shown):
        return problem
    values, _missing = _timer_values(shown)
    fired = [n for n in _TRIGGER_PROPERTIES if values[n] not in _UNSET]
    return f"the timer has triggered: {fired}" if fired else None


def _start_records(journal_text: str) -> list[dict[str, object]]:
    """Keep PID 1's start-job records for the liveness unit.

    Returns
    -------
    list[dict[str, object]]
        One record per start of the unit, in journal order.
    """
    starts: list[dict[str, object]] = []
    for raw in journal_text.splitlines():
        try:
            record = json.loads(raw)
            is_start = (
                record.get("_PID") == "1"
                and record.get("MESSAGE_ID") == START_MESSAGE_ID
                and record.get("UNIT") == LIVENESS_UNIT
            )
        except (ValueError, AttributeError):
            continue
        if is_start:
            starts.append(record)
    return starts


def start_records_problem(history: History, journal_text: str) -> str | None:
    """Pair PID 1's start records with the ledger rows, one for one.

    Membership and a matching total are not enough: ``[A, B, C]`` against
    starts ``[A, A, C]`` has equal counts and every ID listed, yet B never
    started and A started twice. The invocation multisets must be equal.

    Returns
    -------
    str or None
        A reason when a start names no invocation, a run started other than
        once, or a start has no ledger row; ``None`` when they pair exactly.
    """
    starts = _start_records(journal_text)
    named = [str(r["INVOCATION_ID"]) for r in starts if r.get("INVOCATION_ID")]
    if len(named) != len(starts):
        return f"{len(starts) - len(named)} start(s) of the unit name no invocation"
    started = collections.Counter(named)
    listed = collections.Counter(invocation for invocation, _pid in history)
    if unlisted := sorted(started.keys() - listed.keys()):
        return f"PID 1 started the unit for unlisted run(s) {unlisted}"
    if unstarted := sorted(listed.keys() - started.keys()):
        return f"PID 1 logged no start for listed run(s) {unstarted}"
    if mismatched := sorted(i for i in listed if started[i] != listed[i]):
        return f"PID 1 started run(s) {mismatched} other than once per ledger row"
    return None


def completeness_problem(history: History, starts: str, timer: str) -> str | None:
    """Say why *history* may omit a run, if it may.

    Returns
    -------
    str or None
        The first reason from the timer or the start-record comparison.
    """
    return timer_problem(timer) or start_records_problem(history, starts)


class BudgetExhaustedError(RuntimeError):
    """The read's deadline passed before an ownership query could be issued."""


def _remaining(budget: cabc.Callable[[], float]) -> float:
    """Re-read the time left, refusing to proceed when none is.

    Returns
    -------
    float
        A positive per-query cap.

    Raises
    ------
    BudgetExhaustedError
        If the deadline has passed.
    """
    seconds = budget()
    if seconds <= 0:
        message = "the read's time ran out before the next ownership query"
        raise BudgetExhaustedError(message)
    return seconds


def ownership_problem(
    sources: Ownership,
    invocation_id: str,
    pid: int,
    budget: cabc.Callable[[], float],
) -> str | None:
    """Establish that *pid* names this run alone, from all three sources.

    *budget* is asked afresh before each timed query, so the second one never
    inherits the first one's allowance; ``BudgetExhaustedError`` propagates if
    the deadline passes before a query that is still needed.

    Returns
    -------
    str or None
        The first reason it cannot be established, or ``None``.
    """
    history = sources.history()
    if problem := pid_ownership_problem(history, invocation_id, pid):
        return problem
    starts = sources.start_records(_remaining(budget))
    timer = sources.timer_state(_remaining(budget))
    return completeness_problem(history or [], starts, timer)
