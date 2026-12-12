#!/usr/bin/python3
"""Read one liveness run's outcome from the journal without trusting a guess.

The liveness oneshot prints ``outcome=<kind> ...`` to stdout, which journald
attributes to the unit's invocation. Reading that back by the invocation ID has
been observed to return nothing for a run that succeeded, so every attempt asks
twice and still insists on identity:

1. the invocation-indexed query (``_SYSTEMD_INVOCATION_ID=<id>``); and
2. the unit's structured records since the run began, keeping only records
   attributed to the run (see ``codegraph_fixture_journal``): every
   invocation field they name is the run's ID, or none is named and they came
   from the run's own process after it started.

The two answers are merged, counting a journal entry both queries returned
once. A record from another invocation is never accepted. The oneshot logs one
``outcome=`` line per run, so a run with none, or with more than one across
both queries, is a failure, never a pass. The reading is a snapshot: a record
that reaches the journal after the attempt that returned is not seen. The query
path only reads and reports; :func:`main` is the boundary that adds guest
diagnostics.

Usage::

    codegraph_fixture_liveness.py INVOCATION_ID SINCE_EPOCH_SECONDS [TIMEOUT_SECONDS]
"""

from __future__ import annotations

import math
import sys

from codegraph_fixture_diagnostics import diagnostics
from codegraph_fixture_history import (
    LIVENESS_TIMER,
    START_QUERY,
    TIMER_PROPERTIES,
    Ownership,
    read_history,
)
from codegraph_fixture_journal import (
    LIVENESS_UNIT,
    OUTCOME_MARKER,
    JournalQueryError,
    Outcome,
    RunFacts,
    query_journal,
    systemd_run_facts,
    systemd_timer_state,
)
from codegraph_fixture_liveness_query import (
    NO_RECORD,
    READ_TIMEOUT_SECONDS,
    Environment,
    Run,
    try_read,
)
from codegraph_fixture_systemd import POLL_INTERVAL_SECONDS
from codegraph_fixture_timing import REAL_TIMING, Timing, poll

__all__ = [
    "READ_TIMEOUT_SECONDS",
    "SINCE_MARGIN_SECONDS",
    "DuplicateOutcomeError",
    "Environment",
    "JournalQueryError",
    "MissingOutcomeError",
    "RunFacts",
    "main",
    "query_journal",
    "read_outcome",
    "real_ownership",
]

RETRY_SECONDS = 1.0
# A little before the recorded start, so clock granularity cannot hide the run;
# the invocation filter, not the window, is what rejects other runs.
SINCE_MARGIN_SECONDS = 2


class MissingOutcomeError(RuntimeError):
    """No outcome line of the identified run could be read."""

    def __init__(self, invocation_id: str, reason: str) -> None:
        """Record which invocation was sought and why nothing was found."""
        super().__init__(
            f"no {OUTCOME_MARKER} record for {LIVENESS_UNIT} invocation "
            f"{invocation_id}: {reason}"
        )
        self.invocation_id = invocation_id
        self.reason = reason


class DuplicateOutcomeError(RuntimeError):
    """The identified run has more than one outcome line, so none is its result."""

    def __init__(self, invocation_id: str, outcomes: list[Outcome]) -> None:
        """Record the invocation and every line found, with its ``_PID``."""
        evidence = "; ".join(
            f"_PID={outcome.pid or '?'} {outcome.line!r}" for outcome in outcomes
        )
        super().__init__(
            f"{len(outcomes)} {OUTCOME_MARKER} records for {LIVENESS_UNIT} "
            f"invocation {invocation_id}, expected exactly one: {evidence}"
        )
        self.invocation_id = invocation_id
        self.lines = [outcome.line for outcome in outcomes]
        self.pids = [outcome.pid for outcome in outcomes]


def real_ownership() -> Ownership:
    """Wire the ownership sources to the guest's ledger, journal and systemd.

    Returns
    -------
    Ownership
        Sources that read the real history file, PID 1's start records and the
        liveness timer.
    """
    return Ownership(
        history=read_history,
        start_records=lambda timeout: query_journal(START_QUERY, timeout),
        timer_state=lambda timeout: systemd_timer_state(
            LIVENESS_TIMER, TIMER_PROPERTIES, timeout
        ),
    )


def _poll_outcomes(
    environment: Environment, run: Run
) -> tuple[list[Outcome] | None, str]:
    """Retry the merged read until it finds a line or the time bound passes.

    Returns
    -------
    tuple[list[Outcome] or None, str]
        The first nonempty merged reading, or ``None`` at the bound, and the
        last real cause of a failed attempt.
    """
    cause = [NO_RECORD]

    def attempt(deadline: float) -> list[Outcome] | None:
        """Read once, remembering the last real cause.

        Returns
        -------
        list[Outcome] or None
            Outcome lines, or ``None`` to try again.
        """
        outcomes, new_cause = try_read(environment, run, deadline)
        cause[0] = new_cause or cause[0]
        return outcomes

    outcomes = poll(
        attempt,
        environment.timing,
        timeout=environment.timeout_seconds,
        interval=max(RETRY_SECONDS, POLL_INTERVAL_SECONDS),
    )
    return outcomes, cause[0]


def _checked_environment(
    invocation_id: str, environment: Environment | None
) -> Environment:
    """Validate a read request and supply the real environment by default.

    Returns
    -------
    Environment
        The environment the read will use.

    Raises
    ------
    RuntimeError
        If the invocation ID is empty, which would match no particular run.
    ValueError
        If the time bound is not finite: ``inf`` would never expire and
        ``nan`` never compares, so neither bounds the poll.
    """
    if not invocation_id.strip():
        message = f"{LIVENESS_UNIT} reported no InvocationID"
        raise RuntimeError(message)
    checked = environment or Environment(journal=query_journal)
    if not math.isfinite(checked.timeout_seconds):
        message = f"the read timeout must be finite, not {checked.timeout_seconds}"
        raise ValueError(message)
    return checked


def _single_line(run: Run, outcomes: list[Outcome] | None, cause: str) -> list[str]:
    """Hold a finished poll to exactly one outcome line.

    Returns
    -------
    list[str]
        The run's single outcome line.

    Raises
    ------
    MissingOutcomeError
        If no line was found; carries the last real cause.
    DuplicateOutcomeError
        If more than one line was attributed to the run.
    """
    if outcomes is None:
        raise MissingOutcomeError(
            run.invocation_id, f"{cause} (since @{run.since_epoch})"
        )
    if len(outcomes) > 1:
        raise DuplicateOutcomeError(run.invocation_id, outcomes)
    return [outcomes[0].line]


def read_outcome(
    invocation_id: str, since_epoch: int, environment: Environment | None = None
) -> list[str]:
    """Return the one outcome line the identified run logged.

    Parameters
    ----------
    invocation_id
        Systemd invocation ID of the run to read; must be nonempty.
    since_epoch
        Unix time shortly before the run started.
    environment
        Journal, clock and total time bound; the real ones by default.

    Returns
    -------
    list[str]
        Exactly one line containing ``outcome=``.

    Notes
    -----
    The request is checked before the first query: an empty ID raises
    ``RuntimeError`` and a time bound that is not finite raises ``ValueError``.
    After polling, no line raises ``MissingOutcomeError`` and more than one
    line, across both queries of the attempt that found one, raises
    ``DuplicateOutcomeError``.
    """
    checked = _checked_environment(invocation_id, environment)
    run = Run(invocation_id, since_epoch - SINCE_MARGIN_SECONDS)
    outcomes, cause = _poll_outcomes(checked, run)
    return _single_line(run, outcomes, cause)


def main(argv: list[str], *, timing: Timing = REAL_TIMING) -> int:
    """Print the run's outcome lines, or the failure with diagnostics.

    Parameters
    ----------
    argv
        ``INVOCATION_ID SINCE_EPOCH_SECONDS [TIMEOUT_SECONDS]``.
    timing
        Clock and sleep for the read.

    Returns
    -------
    int
        Zero when the identified run's one outcome was found, otherwise one.
    """
    try:
        invocation_id, since_text, *optional = argv
        timeout = float(optional[0]) if optional else READ_TIMEOUT_SECONDS
        environment = Environment(
            query_journal, timing, timeout, systemd_run_facts, real_ownership()
        )
        lines = read_outcome(invocation_id, int(since_text), environment)
    except (ValueError, RuntimeError) as error:
        print(f"[codegraph-fixture-liveness] {error}", file=sys.stderr)
        if isinstance(error, RuntimeError):
            print(diagnostics((LIVENESS_UNIT,)), file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
