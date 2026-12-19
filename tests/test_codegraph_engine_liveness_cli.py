"""The liveness check's process boundary: command line, journal and exit status.

The decision returns a domain ``Outcome``; :mod:`codegraph_liveness.cli` turns
it into the exit status and :func:`codegraph_liveness.systemd.outcome_line`
into the journal line an operator reads. These tests pin that vocabulary for
every outcome the decision can return, check that :func:`main` journals the
outcome of the run it made, and treat the command line as the role's
contract: every option required, every value in range.

Run with::

    make test
"""

from __future__ import annotations

import pytest
from codegraph_liveness_support import (
    CLI_ARGV,
    WORKSPACE,
    FakeHost,
    engine_state,
    liveness_module,
)
from codegraph_telemetry_support import RecordingSink, telemetry_module

check = liveness_module("check")
cli = liveness_module("cli")
exchange = liveness_module("exchange")
policy = liveness_module("policy")
systemd = liveness_module("systemd")
journal = telemetry_module("codegraph_telemetry", "journal")

Kind = check.OutcomeKind
Skip = check.SkipReason
Problem = policy.HistoryProblem
TIMEOUT = exchange.INITIALIZE_TIMEOUT
RESTARTED = check.Outcome(
    Kind.RESTARTED, failure=TIMEOUT, attempts=3, restarts_in_window=1
)


@pytest.mark.parametrize(
    ("outcome", "line", "status"),
    [
        (
            check.Outcome(Kind.HEALTHY, attempt=1, elapsed_ms=0),
            "outcome=healthy attempt=1 elapsed_ms=0",
            0,
        ),
        (
            check.Outcome(Kind.SKIPPED, skip_reason=Skip.STARTUP_GRACE),
            "outcome=skipped reason=startup-grace",
            0,
        ),
        (
            check.Outcome(Kind.SKIPPED, skip_reason=Skip.ENGINE_INACTIVE),
            "outcome=skipped reason=engine-inactive",
            0,
        ),
        (
            check.Outcome(Kind.SKIPPED, skip_reason=Skip.ENGINE_RESTARTED, attempt=3),
            "outcome=skipped reason=engine-restarted attempt=3",
            0,
        ),
        (
            check.Outcome(Kind.SKIPPED, skip_reason=Skip.STATE_UNAVAILABLE),
            "outcome=skipped reason=state-unavailable",
            1,
        ),
        (
            RESTARTED,
            (
                "outcome=restarted reason=initialize-timeout attempts=3"
                " restarts_in_window=1"
            ),
            0,
        ),
        (
            RESTARTED._replace(history_problem=Problem.UNREADABLE),
            (
                "outcome=restarted reason=initialize-timeout attempts=3"
                " restarts_in_window=1 history=unreadable"
            ),
            0,
        ),
        (
            RESTARTED._replace(kind=Kind.RESTART_SUPPRESSED, restarts_in_window=3),
            (
                "outcome=restart-suppressed reason=initialize-timeout attempts=3"
                " restarts_in_window=3"
            ),
            3,
        ),
        (
            RESTARTED._replace(
                kind=Kind.RESTART_SUPPRESSED,
                restarts_in_window=3,
                is_history_written=False,
            ),
            (
                "outcome=restart-suppressed reason=initialize-timeout attempts=3"
                " restarts_in_window=3 history=unwritable"
            ),
            3,
        ),
        (
            check.Outcome(
                Kind.RESTART_FAILED,
                failure=exchange.SOCKET_UNAVAILABLE,
                attempts=3,
                history_problem=Problem.DAMAGED,
            ),
            (
                "outcome=restart-failed reason=socket-unavailable attempts=3"
                " history=damaged"
            ),
            4,
        ),
        (
            check.Outcome(
                Kind.RESTART_FAILED,
                failure=TIMEOUT,
                attempts=3,
                history_problem=Problem.DAMAGED,
                is_history_written=False,
            ),
            (
                "outcome=restart-failed reason=initialize-timeout attempts=3"
                " history=unwritable history_read=damaged"
            ),
            4,
        ),
    ],
    ids=[
        "healthy",
        "startup-grace",
        "engine-inactive",
        "engine-restarted",
        "state-unavailable",
        "restarted",
        "restarted-unreadable-history",
        "suppressed",
        "suppressed-unwritable-history",
        "restart-failed",
        "unrecordable",
    ],
)
def test_each_outcome_has_one_journal_line_and_exit_status(
    outcome: object, line: str, status: int
) -> None:
    """The journal vocabulary and exit statuses are fixed at the boundary."""
    assert systemd.outcome_line(outcome) == line, (
        "the outcome must render as the documented journal line"
    )
    assert cli.exit_status(outcome) == status, (
        "the outcome must map to the documented exit status"
    )


def test_every_outcome_kind_has_an_exit_status() -> None:
    """A new outcome kind cannot reach ``main`` without a mapped status."""
    assert set(cli.EXIT_STATUSES) == set(Kind), (
        "every outcome kind must have an exit status"
    )


def test_main_journals_the_outcome_and_returns_its_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """One run writes exactly its outcome line and exits with its status."""
    host = FakeHost(states=[engine_state()], probes=[TIMEOUT])
    monkeypatch.setattr(cli, "system_emitter", lambda: None)
    monkeypatch.setattr(
        cli, "system_boundaries", lambda _options, _emitter: host.boundaries()
    )

    status = cli.main(CLI_ARGV)

    assert status == 0, "a restarted engine must exit 0"
    assert capsys.readouterr().out == (
        "outcome=restarted reason=initialize-timeout attempts=3 restarts_in_window=1\n"
    ), "main must journal exactly the run's outcome line"
    assert host.restarts == 1, "main must run the decision it journals"


def test_main_emits_the_probe_record_beside_the_journal_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The structured record accompanies, and never replaces, the diagnostic."""
    host = FakeHost(states=[engine_state()], probes=[TIMEOUT])
    sink = RecordingSink()
    monkeypatch.setattr(cli, "system_emitter", lambda: journal.Emitter(sink))
    monkeypatch.setattr(
        cli, "system_boundaries", lambda _options, _emitter: host.boundaries()
    )

    cli.main(CLI_ARGV)

    assert capsys.readouterr().out.startswith("outcome=restarted "), (
        "the operator's journal line is unchanged"
    )
    entries = sink.entries()
    assert [entry["CODEGRAPH_EVENT"] for entry in entries] == ["engine_probe"], (
        "one probe record is emitted per run"
    )
    assert entries[0]["CODEGRAPH_PROBE_FAILURE"] == "initialize_timeout", (
        "the failure category is the fixed token, not the diagnostic text"
    )
    assert sink.is_closed, "the run releases its journal socket"


def test_the_rendered_command_line_parses() -> None:
    """The role's full option set yields the expected thresholds and targets."""
    parsed = cli.parse(CLI_ARGV)
    assert (parsed.unit, parsed.socket_path, parsed.workspace) == (
        "codegraph-engine.service",
        "/run/codegraph/cg-engine.sock",
        WORKSPACE,
    ), "the adapters' targets must parse from the rendered options"
    assert parsed.settings == (60.0, 3, 30.0, 600.0, 3, 3600.0), (
        "the thresholds must parse from the rendered options"
    )
    assert str(parsed.state_path) == "/var/lib/codegraph-liveness/restarts.json", (
        "the state path must parse from the rendered options"
    )


@pytest.mark.parametrize(
    "argv",
    [
        CLI_ARGV[:-1],
        [*CLI_ARGV, "--attempts=0"],
        [*CLI_ARGV, "--timeout=0"],
        [*CLI_ARGV, "--max-restarts=-1"],
        [*CLI_ARGV, "--retry-delay=-1"],
        [*CLI_ARGV, "--attempts="],
    ],
    ids=[
        "missing-option",
        "no-attempts",
        "zero-timeout",
        "negative-budget",
        "negative-delay",
        "empty-value",
    ],
)
def test_an_incomplete_or_out_of_range_command_line_is_refused(argv: list[str]) -> None:
    """A template that rendered a bad value fails instead of defaulting."""
    with pytest.raises(SystemExit) as refusal:
        cli.parse(argv)
    assert refusal.value.code == 2, (
        "argparse must refuse the command line with status 2"
    )
