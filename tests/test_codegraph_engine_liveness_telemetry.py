"""The liveness check's structured telemetry records.

The check journals a free-form diagnostic line for the operator and, beside
it, restricted ``CODEGRAPH_`` fields for the metrics sampler. These tests pin
the fixed vocabularies those fields use, that the restart announcement
precedes the restart itself, and that telemetry never changes the decision.

Run with::

    make test
"""

from __future__ import annotations

import pytest
from codegraph_liveness_support import CLI_ARGV, FakeHost, engine_state, liveness_module
from codegraph_telemetry_support import RecordingSink, telemetry_module

check = liveness_module("check")
cli = liveness_module("cli")
exchange = liveness_module("exchange")
policy = liveness_module("policy")
systemd = liveness_module("systemd")
telemetry = liveness_module("telemetry")
journal = telemetry_module("codegraph_telemetry", "journal")
decode = telemetry_module("codegraph_telemetry", "decode")

Kind = check.OutcomeKind
Skip = check.SkipReason


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (
            check.Outcome(Kind.HEALTHY, attempt=2, elapsed_ms=1500),
            {
                "outcome": "healthy",
                "history": "ok",
                "attempt": 2,
                "elapsed_seconds": 1.5,
            },
        ),
        (
            check.Outcome(Kind.SKIPPED, skip_reason=Skip.STARTUP_GRACE),
            {"outcome": "skipped", "history": "ok", "skip_reason": "startup_grace"},
        ),
        (
            check.Outcome(
                Kind.RESTARTED,
                failure=exchange.DISCONNECTED,
                attempts=3,
                restarts_in_window=1,
            ),
            {
                "outcome": "restarted",
                "history": "ok",
                "attempts": 3,
                "restarts_in_window": 1,
                "probe_failure": "disconnected",
            },
        ),
        (
            check.Outcome(
                Kind.RESTART_SUPPRESSED,
                failure="surprising",
                attempts=3,
                restarts_in_window=3,
                history_problem=policy.HistoryProblem.DAMAGED,
            ),
            {
                "outcome": "restart_suppressed",
                "history": "damaged",
                "attempts": 3,
                "restarts_in_window": 3,
                "probe_failure": "other",
            },
        ),
        (
            check.Outcome(
                Kind.RESTART_FAILED,
                failure=exchange.SOCKET_UNAVAILABLE,
                attempts=3,
                is_history_written=False,
            ),
            {
                "outcome": "restart_failed",
                "history": "unwritable",
                "attempts": 3,
                "probe_failure": "socket_unavailable",
            },
        ),
    ],
    ids=["healthy", "skipped", "restarted", "suppressed-unknown", "failed-unwritable"],
)
def test_each_outcome_maps_to_fixed_vocabulary_fields(
    outcome: object, expected: dict[str, object]
) -> None:
    """Outcomes become tokens from the schema, never the diagnostic's text."""
    assert telemetry.probe_fields(outcome) == expected, (
        "the fields must be exactly the applicable schema tokens"
    )


def test_every_outcome_and_skip_reason_has_a_schema_token() -> None:
    """A new outcome kind cannot be added without extending the schema."""
    schema = telemetry_module("codegraph_telemetry", "schema")
    assert {kind.name.lower() for kind in Kind} == set(
        schema.FIELDS["OUTCOME"].tokens
    ), (
        "expected {kind.name.lower() for kind in Kind} == set(schema.FIELDS['OUTCOME'].tokens)"
    )
    assert {reason.name.lower() for reason in Skip} == set(
        schema.FIELDS["SKIP_REASON"].tokens
    ), (
        "expected {reason.name.lower() for reason in Skip} == set(schema.FIELDS['SKIP_REASON'].tokens)"
    )


def test_every_failure_category_the_probe_can_return_has_a_token() -> None:
    """The probe's closed failure vocabulary maps without falling to ``other``."""
    categories = {
        exchange.SOCKET_UNAVAILABLE,
        exchange.INITIALIZE_TIMEOUT,
        exchange.DISCONNECTED,
        exchange.INVALID_RESPONSE,
    }
    tokens = {
        telemetry.probe_fields(check.Outcome(Kind.RESTARTED, failure=category))[
            "probe_failure"
        ]
        for category in categories
    }
    assert "other" not in tokens, "no probe category may collapse into other"
    assert len(tokens) == len(categories), "each category keeps its own token"


def test_the_restart_is_announced_before_systemctl_runs() -> None:
    """The cause precedes systemd's own record of the restart in the journal."""
    order: list[str] = []

    def runner(argv: list[str]) -> object:
        """Pretend systemctl succeeded after noting that it ran."""
        order.append("systemctl")
        return systemd.subprocess.CompletedProcess(argv, 0, "", "")

    engine = systemd.SystemdEngine(
        "codegraph-engine.service",
        runner,
        lambda: 0.0,
        lambda: order.append("announce"),
    )

    assert engine.restart(), "the restart succeeded"
    assert order == ["announce", "systemctl"], "the announcement comes first"


def test_the_restart_announcement_is_a_liveness_restart_record() -> None:
    """The record names the fixed reason the sampler attributes the start to."""
    sink = RecordingSink()

    telemetry.announce_restart(journal.Emitter(sink))

    record = decode.decode_entry(sink.entries()[0])
    assert record is not None, "the announcement is valid telemetry"
    assert (record.source, record.event) == ("liveness", "engine_restart"), (
        "expected (record.source, record.event) == ('liveness', 'engine_restart')"
    )
    assert dict(record.fields) == {
        "restart_reason": "liveness_check",
        "restart_action": "restart",
    }, "the reason is the fixed liveness token"


def test_a_missing_emitter_changes_nothing() -> None:
    """Without the package the check keeps its decision and its journal line."""
    host = FakeHost(states=[engine_state()], probes=[exchange.INITIALIZE_TIMEOUT])
    outcome = check.run(check.Settings(60.0, 1, 0.0, 0.0, 3, 3600.0), host.boundaries())

    telemetry.record_outcome(None, outcome)
    telemetry.announce_restart(None)

    assert outcome.kind is Kind.RESTARTED, "the decision is unaffected"


def test_a_refusing_journal_never_changes_the_cli_result(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A journal that drops every record leaves status, line and restart as is."""
    host = FakeHost(states=[engine_state()], probes=[exchange.INITIALIZE_TIMEOUT])
    sink = RecordingSink(is_accepting=False)
    monkeypatch.setattr(cli, "system_emitter", lambda: journal.Emitter(sink))
    monkeypatch.setattr(
        cli, "system_boundaries", lambda _options, _emitter: host.boundaries()
    )

    status = cli.main(CLI_ARGV)

    assert status == 0, "a restarted engine still exits 0"
    assert capsys.readouterr().out == (
        "outcome=restarted reason=initialize-timeout attempts=3 restarts_in_window=1\n"
    ), "the operator's journal line is unchanged"
    assert host.restarts == 1, "the decision still restarted the engine"
    assert sink.is_closed, "the socket is released even when every send fails"


def test_a_refusing_journal_never_blocks_the_restart_announcement() -> None:
    """The restart callback swallows a refused announcement and the restart runs."""
    order: list[str] = []
    emitter = journal.Emitter(RecordingSink(is_accepting=False))

    def runner(argv: list[str]) -> object:
        """Pretend systemctl succeeded after noting that it ran."""
        order.append("systemctl")
        return systemd.subprocess.CompletedProcess(argv, 0, "", "")

    engine = systemd.SystemdEngine(
        "codegraph-engine.service",
        runner,
        lambda: 0.0,
        lambda: telemetry.announce_restart(emitter),
    )

    assert engine.restart(), "the restart succeeds although the announcement failed"
    assert order == ["systemctl"], "systemctl ran despite the refused announcement"


def test_without_the_telemetry_package_there_is_no_emitter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A partial install degrades to the diagnostic line alone."""

    def refuse(_name: str) -> object:
        """Refuse the import as an absent package would."""
        raise ImportError

    monkeypatch.setattr(telemetry.importlib, "import_module", refuse)

    assert telemetry.system_emitter() is None, "a missing package is not an error"
