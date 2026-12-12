"""Behaviour of the CodeGraph engine liveness check's restart decision.

The check restarts ``codegraph-engine.service`` only when the engine is active,
past its start-up grace period, the same process across every failed attempt
(the last included), and within a restart budget it can record. These tests
drive :func:`codegraph_liveness.check.run` through a :class:`FakeHost` that
implements every port in memory, so each branch is checked without systemd,
root, a socket or the filesystem, and pin the domain outcome each run returns.
``tests/test_codegraph_engine_liveness_cli.py`` pins how those outcomes
read in the journal and map to exit statuses.

Run with::

    make test
"""

from __future__ import annotations

import typing as typ

import pytest
from codegraph_liveness_support import (
    ENGINE_PID,
    FakeHost,
    engine_state,
    liveness_module,
    settings,
)

if typ.TYPE_CHECKING:
    import pathlib

budget = liveness_module("budget")
check = liveness_module("check")
exchange = liveness_module("exchange")
policy = liveness_module("policy")

Kind = check.OutcomeKind
Skip = check.SkipReason
Problem = policy.HistoryProblem
TIMEOUT = exchange.INITIALIZE_TIMEOUT
NOW = 1_000_000.0
RESTARTED = check.Outcome(
    Kind.RESTARTED, failure=TIMEOUT, attempts=3, restarts_in_window=1
)


def _run(host: FakeHost, **overrides: object) -> object:
    """Run one check against ``host`` with the role's default thresholds.

    Returns
    -------
    object
        The check's ``Outcome``.
    """
    return check.run(settings(**overrides), host.boundaries())


def test_a_responsive_engine_is_left_alone() -> None:
    """One answered probe ends the run without a restart."""
    host = FakeHost(states=[engine_state()], probes=[None])

    assert _run(host) == check.Outcome(Kind.HEALTHY, attempt=1, elapsed_ms=0), (
        "the outcome must report a healthy first attempt"
    )
    assert host.probe_calls == [60.0], "exactly one probe must run, bounded"
    assert host.restarts == 0, "a healthy engine must not be restarted"
    assert host.saved is None, "a healthy run must not spend restart budget"


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        (engine_state(active=False), Skip.ENGINE_INACTIVE),
        (engine_state(uptime=599.0), Skip.STARTUP_GRACE),
    ],
)
def test_an_engine_that_is_stopped_or_starting_is_not_judged(
    state: object, reason: object
) -> None:
    """An operator's stop or a cold start is never probed, let alone restarted."""
    host = FakeHost(states=[state], probes=[TIMEOUT])

    assert _run(host) == check.Outcome(Kind.SKIPPED, skip_reason=reason), (
        "the outcome must name the skip reason"
    )
    assert not host.probe_calls, "a stopped or starting engine must not be probed"
    assert host.restarts == 0, "a stopped or starting engine must not be restarted"


def test_an_unreadable_unit_is_reported_rather_than_guessed() -> None:
    """An unreadable unit decides nothing and says so."""
    host = FakeHost(states=[None], probes=[TIMEOUT])

    assert _run(host) == check.Outcome(
        Kind.SKIPPED, skip_reason=Skip.STATE_UNAVAILABLE
    ), "the outcome must report the unreadable state"
    assert not host.probe_calls, "nothing may be probed without the unit's state"


def test_a_transient_failure_is_retried_before_judging() -> None:
    """A probe that recovers on a later attempt reports healthy, not restarted."""
    host = FakeHost(states=[engine_state()], probes=[TIMEOUT, None])

    assert _run(host) == check.Outcome(Kind.HEALTHY, attempt=2, elapsed_ms=0), (
        "the outcome must report the attempt that answered"
    )
    assert host.sleeps == [30.0], "attempts must be spaced by the retry delay"
    assert host.restarts == 0, "a recovered engine must not be restarted"


def test_an_unresponsive_engine_is_restarted_after_every_attempt_fails() -> None:
    """Three failed probes on one process restart it and record the restart."""
    host = FakeHost(states=[engine_state()], probes=[TIMEOUT])

    assert _run(host) == RESTARTED, "the outcome must report the restart"
    assert len(host.probe_calls) == 3, (
        "every configured attempt must run before a restart"
    )
    assert host.state_reads == 4, (
        "the unit must be read before probing and after every failed attempt"
    )
    assert host.restarts == 1, "the engine must be restarted once"
    assert host.saved == [NOW], "the restart must be recorded in the history"


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        (engine_state(pid=ENGINE_PID + 1, uptime=1.0), Skip.ENGINE_RESTARTED),
        (engine_state(active=False), Skip.ENGINE_INACTIVE),
        (None, Skip.STATE_UNAVAILABLE),
    ],
    ids=["replaced", "stopped", "unreadable"],
)
@pytest.mark.parametrize("failed_attempts", [1, 3], ids=["first", "final"])
def test_an_engine_that_changes_during_a_probe_is_not_restarted(
    changed: object, reason: object, failed_attempts: int
) -> None:
    """A new, stopped or unknown process is not the one that failed.

    The final case covers a change during the last probe: the unit is re-read
    after it, so the run still skips rather than restart a replacement or
    start an engine an operator has just stopped.
    """
    states = [engine_state()] * failed_attempts + [changed]
    host = FakeHost(states=states, probes=[TIMEOUT])

    assert _run(host) == check.Outcome(
        Kind.SKIPPED, skip_reason=reason, attempt=failed_attempts
    ), "the outcome must name why the run stopped, and when"
    assert len(host.probe_calls) == failed_attempts, (
        "probing must stop once the engine changes"
    )
    assert host.restarts == 0, "a changed engine must not be restarted"
    assert host.saved is None, "a changed engine must not spend restart budget"


def test_a_spent_budget_suppresses_the_restart() -> None:
    """At the window's limit the check reports and leaves the engine alone."""
    recent = [NOW - 600.0 * offset for offset in (1, 2, 3)]
    host = FakeHost(
        states=[engine_state()],
        probes=[TIMEOUT],
        history=policy.HistoryRead(recent, None),
    )

    assert _run(host) == RESTARTED._replace(
        kind=Kind.RESTART_SUPPRESSED, restarts_in_window=3
    ), "the outcome must report the suppressed restart"
    assert host.restarts == 0, "a spent budget must not restart the engine"


def test_restarts_outside_the_window_do_not_count() -> None:
    """Expired history is dropped, so the budget renews after the window."""
    expired = [NOW - 3600.0 - offset for offset in (1, 2, 3)]
    host = FakeHost(
        states=[engine_state()],
        probes=[TIMEOUT],
        history=policy.HistoryRead(expired, None),
    )

    assert _run(host) == RESTARTED, "a renewed budget must restart the engine"
    assert host.restarts == 1, "a renewed budget must restart the engine"
    assert host.saved == [NOW], "expired restarts must be dropped from the history"


def test_a_zero_budget_only_observes() -> None:
    """``max_restarts=0`` turns the check into a monitor that never restarts."""
    host = FakeHost(states=[engine_state()], probes=[TIMEOUT])

    assert _run(host, max_restarts=0) == RESTARTED._replace(
        kind=Kind.RESTART_SUPPRESSED, restarts_in_window=0
    ), "a zero budget must report a suppressed restart"
    assert host.restarts == 0, "a zero budget must never restart the engine"


def test_a_failed_restart_still_spends_budget() -> None:
    """A unit that cannot restart must not be retried on every timer run."""
    host = FakeHost(
        states=[engine_state()],
        probes=[exchange.SOCKET_UNAVAILABLE],
        failing=frozenset({"restart"}),
    )

    assert _run(host) == check.Outcome(
        Kind.RESTART_FAILED, failure=exchange.SOCKET_UNAVAILABLE, attempts=3
    ), "the outcome must report the failed restart"
    assert host.restarts == 1, "the restart must have been attempted"
    assert host.saved == [NOW], "a failed restart must still be recorded"


def test_an_unrecordable_restart_is_not_issued() -> None:
    """Without a record the budget cannot bound restarts, so none is made."""
    host = FakeHost(
        states=[engine_state()], probes=[TIMEOUT], failing=frozenset({"save"})
    )

    assert _run(host) == RESTARTED._replace(
        kind=Kind.RESTART_FAILED, restarts_in_window=None, is_history_written=False
    ), "the outcome must report the history that could not be written"
    assert host.restarts == 0, "an unrecordable restart must not be issued"


def test_a_history_that_can_be_neither_read_nor_written_reports_both() -> None:
    """Both problems reach the journal, and the unrecordable restart is not made."""
    host = FakeHost(
        states=[engine_state()],
        probes=[TIMEOUT],
        history=policy.HistoryRead([], Problem.DAMAGED),
        failing=frozenset({"save"}),
    )

    assert _run(host) == check.Outcome(
        Kind.RESTART_FAILED,
        failure=TIMEOUT,
        attempts=3,
        history_problem=Problem.DAMAGED,
        is_history_written=False,
    ), "the outcome must name the write and the read problem"
    assert host.restarts == 0, "an unrecordable restart must not be issued"


@pytest.mark.parametrize(
    "content",
    [b"\xff\xfe", b'{"restarts": [1' + b"0" * 400 + b"]}", b'{"restarts": [1e400]}'],
    ids=["invalid-utf8", "oversized-integer", "infinite"],
)
def test_a_damaged_history_file_is_rewritten_by_the_next_restart(
    tmp_path: pathlib.Path, content: bytes
) -> None:
    """The real file adapter turns bad content into one outcome, not a traceback."""
    store = budget.FileHistory(tmp_path / "restarts.json")
    store.path.write_bytes(content)
    host = FakeHost(states=[engine_state()], probes=[TIMEOUT])
    clocks = check.Clocks(lambda: 10_000.0, lambda: NOW, host.sleeps.append)
    boundaries = check.Boundaries(host, clocks, host.probe, store)

    assert check.run(settings(), boundaries) == RESTARTED._replace(
        history_problem=Problem.DAMAGED
    ), "the outcome must name the damaged history"
    assert host.restarts == 1, "the engine must still be restarted"
    assert store.load() == policy.HistoryRead([NOW], None), (
        "the restart must replace the damaged file with a valid history"
    )


@pytest.mark.parametrize("problem", list(Problem))
def test_a_history_problem_is_reported_and_counts_as_empty(problem: object) -> None:
    """A bad state file must neither block recovery nor pass unremarked."""
    host = FakeHost(
        states=[engine_state()],
        probes=[TIMEOUT],
        history=policy.HistoryRead([], problem),
    )

    assert _run(host) == RESTARTED._replace(history_problem=problem), (
        "the outcome must name the history problem"
    )
    assert host.restarts == 1, "the engine must still be restarted"


def test_a_single_attempt_never_sleeps() -> None:
    """With one attempt the check judges at once, with no retry delay."""
    host = FakeHost(states=[engine_state()], probes=[TIMEOUT])

    assert _run(host, attempts=1) == RESTARTED._replace(attempts=1), (
        "a single failed attempt must restart the engine"
    )
    assert not host.sleeps, "a single attempt must not wait"
    assert host.restarts == 1, "a single failed attempt must restart the engine"
