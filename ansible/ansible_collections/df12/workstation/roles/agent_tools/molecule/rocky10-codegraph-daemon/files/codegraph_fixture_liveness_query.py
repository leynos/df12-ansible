"""One attempt at reading a liveness run's outcome lines from the journal.

``codegraph_fixture_liveness`` owns the retry policy, the cardinality rule and
the command line; this module owns what a single attempt does. It asks the
invocation index and the unit's records, attributes each answer (see
``codegraph_fixture_journal``), gathers PID-ownership evidence only when an
unattributed record would change the result, and merges both answers so one
journal entry seen by both queries counts once. Every query is capped by the
time left before the read's shared deadline, and none starts once it has
passed.
"""

from __future__ import annotations

import dataclasses
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tool and argv vector only.
import typing as typ

from codegraph_fixture_history import (
    BudgetExhaustedError,
    Ownership,
    ownership_problem,
)
from codegraph_fixture_journal import (
    LIVENESS_UNIT,
    JournalQueryError,
    Outcome,
    RunFacts,
    merge_outcomes,
    structured_outcomes,
)
from codegraph_fixture_timing import REAL_TIMING, Timing

if typ.TYPE_CHECKING:
    import collections.abc as cabc

READ_TIMEOUT_SECONDS = 10.0
QUERY_TIMEOUT_SECONDS = 5.0
NO_RECORD = "no matching record"

type Journal = cabc.Callable[[list[str], float], str]
type FactsReader = cabc.Callable[[str, float], RunFacts | None]


@dataclasses.dataclass(frozen=True, slots=True)
class Environment:
    """What a read depends on: its journal, its clock and its total time bound."""

    journal: Journal
    timing: Timing = REAL_TIMING
    timeout_seconds: float = READ_TIMEOUT_SECONDS
    # The run's ExecMainPID and start, and the evidence that the scenario's run
    # history is complete; without both no unattributed record is accepted.
    run_facts: FactsReader | None = None
    ownership: Ownership | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class Run:
    """The liveness run whose outcome is sought."""

    invocation_id: str
    since_epoch: int


class OwnershipError(RuntimeError):
    """An unattributed record was found but its PID cannot be tied to the run."""


def _budget(environment: Environment, deadline: float) -> float:
    """Read the clock once and return one command's time cap.

    Returns
    -------
    float
        Seconds the next command may take; zero or less means none is left.
    """
    return min(QUERY_TIMEOUT_SECONDS, deadline - environment.timing.now())


def _ask(environment: Environment, deadline: float, argv: list[str]) -> str | None:
    """Run one journal query within the time left, or not at all.

    Returns
    -------
    str or None
        The query's stdout, or ``None`` when the budget was already spent.
    """
    budget = _budget(environment, deadline)
    return None if budget <= 0 else environment.journal(argv, budget)


def _run_facts(environment: Environment, run: Run, deadline: float) -> RunFacts | None:
    """Look up the run's ExecMainPID and start, treating any failure as unknown.

    Returns
    -------
    RunFacts or None
        The facts, or ``None`` when they cannot be established in time.
    """
    budget = _budget(environment, deadline)
    if environment.run_facts is None or budget <= 0:
        return None
    try:
        return environment.run_facts(run.invocation_id, budget)
    except (subprocess.TimeoutExpired, OSError):
        return None


def _ownership_problem(
    environment: Environment, run: Run, facts: RunFacts, deadline: float
) -> str | None:
    """Ask the ownership sources whether the PID names this run alone.

    Returns
    -------
    str or None
        Why it does not, or ``None`` when ownership is established.
    """
    if environment.ownership is None:
        return "no run history is configured"
    return ownership_problem(
        environment.ownership,
        run.invocation_id,
        facts.main_pid,
        lambda: _budget(environment, deadline),
    )


@dataclasses.dataclass(frozen=True, slots=True)
class _Candidates:
    """What the unit's records offer once attribution has been applied."""

    attributed: list[Outcome]
    with_pid: list[Outcome]
    indexed: list[Outcome]

    @property
    def has_accepted(self) -> bool:
        """Report whether either query already attributed a line to the run."""
        return bool(self.attributed or self.indexed)


def _pid_candidates(
    invocation_id: str, records: str, facts: RunFacts | None
) -> tuple[list[Outcome], list[Outcome] | None]:
    """Split the unit's lines into attributed ones and PID-admitted ones.

    Returns
    -------
    tuple[list[Outcome], list[Outcome] or None]
        The attributed lines, and the lines with unattributed candidates
        admitted, or ``None`` when no candidate would change the result.
    """
    attributed = structured_outcomes(invocation_id, records, None)
    if facts is None:
        return attributed, None
    with_pid = structured_outcomes(invocation_id, records, facts)
    return attributed, (None if with_pid == attributed else with_pid)


def _refused(candidates: _Candidates, problem: str) -> list[Outcome]:
    """Apply a refusal: never admit the candidate, keep what was attributed.

    Returns
    -------
    list[Outcome]
        The attributed unit lines, when either query attributed a line.

    Raises
    ------
    OwnershipError
        If neither query attributed a line, so the refused candidate was the
        only possible outcome.
    """
    if not candidates.has_accepted:
        raise OwnershipError(problem)
    return candidates.attributed


def _decide_ownership(
    environment: Environment,
    run: Run,
    deadline: float,
    facts_and_candidates: tuple[RunFacts, _Candidates],
) -> list[Outcome] | None:
    """Admit the PID candidates only when ownership of the PID is established.

    A refusal is applied by :func:`_refused`, so it may raise
    ``OwnershipError`` when the candidate was the only possible outcome.

    Returns
    -------
    list[Outcome] or None
        The lines to use, or ``None`` when the deadline passed before ownership
        could be decided and nothing was attributed.
    """
    facts, candidates = facts_and_candidates
    try:
        problem = _ownership_problem(environment, run, facts, deadline)
    except BudgetExhaustedError:
        # No time to decide: keep what is attributed, and the previous cause.
        return candidates.attributed if candidates.has_accepted else None
    if problem is None:
        return candidates.with_pid
    return _refused(candidates, problem)


def _unit_outcomes(
    environment: Environment, run: Run, deadline: float, unit: tuple[str, list[Outcome]]
) -> list[Outcome] | None:
    """Pick the run's outcome lines from the unit's records.

    Ownership evidence is gathered only when a PID would decide the outcome,
    that is, when admitting unattributed records changes what is returned.
    *unit* holds the unit's records and the lines the index already accepted,
    so a refused candidate is judged against both queries: it is never
    admitted, and it fails the attempt (``OwnershipError``, raised by
    :func:`_refused`) only when neither query attributed a line to the run.

    Returns
    -------
    list[Outcome] or None
        Outcome lines, possibly none; ``None`` when the deadline passed before
        ownership could be decided.
    """
    records, indexed = unit
    facts = _run_facts(environment, run, deadline)
    attributed, with_pid = _pid_candidates(run.invocation_id, records, facts)
    if facts is None or with_pid is None:
        return attributed
    candidates = _Candidates(attributed, with_pid, indexed)
    return _decide_ownership(environment, run, deadline, (facts, candidates))


def _indexed_outcomes(
    environment: Environment, run: Run, deadline: float
) -> list[Outcome] | None:
    """Ask the invocation index for the run's outcome lines.

    Returns
    -------
    list[Outcome] or None
        Outcome lines (possibly none), or ``None`` when no time was left.
    """
    indexed = _ask(
        environment,
        deadline,
        [f"_SYSTEMD_INVOCATION_ID={run.invocation_id}", "--output=json"],
    )
    # The index matches one field only; the other may still name another run.
    return (
        None
        if indexed is None
        else structured_outcomes(run.invocation_id, indexed, None)
    )


def _unit_query_outcomes(
    environment: Environment, run: Run, deadline: float, indexed: list[Outcome]
) -> list[Outcome] | None:
    """Ask for the unit's records since the run began and attribute them.

    Returns
    -------
    list[Outcome] or None
        Outcome lines (possibly none), or ``None`` when no time was left.
    """
    records = _ask(
        environment,
        deadline,
        ["-u", LIVENESS_UNIT, f"--since=@{run.since_epoch}", "--output=json"],
    )
    return (
        None
        if records is None
        else _unit_outcomes(environment, run, deadline, (records, indexed))
    )


def attempt_once(
    environment: Environment, run: Run, deadline: float
) -> list[Outcome] | None:
    """Run both queries once and merge their answers.

    Both always run, so a line only one of them can see still counts towards
    the run's single outcome.

    Returns
    -------
    list[Outcome] or None
        The merged outcome lines (possibly none), or ``None`` when the budget
        ran out before both queries could be issued.
    """
    indexed = _indexed_outcomes(environment, run, deadline)
    if indexed is None:
        return None
    unit = _unit_query_outcomes(environment, run, deadline, indexed)
    return None if unit is None else merge_outcomes(indexed, unit)


def try_read(
    environment: Environment, run: Run, deadline: float
) -> tuple[list[Outcome] | None, str | None]:
    """Make one attempt, turning a failed query into a named cause.

    Returns
    -------
    tuple[list[Outcome] or None, str or None]
        The outcome lines (``None`` to try again) and the new cause, or
        ``None`` when the attempt says nothing new about why.
    """
    try:
        lines = attempt_once(environment, run, deadline)
    except OwnershipError as error:
        return None, f"PID ownership not established: {error}"
    except (subprocess.TimeoutExpired, OSError, JournalQueryError) as error:
        return None, f"journalctl failed ({type(error).__name__}): {error}"
    if lines is None:
        return None, None
    return (lines or None), NO_RECORD
