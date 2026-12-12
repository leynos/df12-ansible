"""Unit tests for the CodeGraph fixture's liveness outcome reader.

The liveness oneshot's outcome was once read back empty by invocation ID for a
run that succeeded. The reader must recover from that without accepting another
run's record, a record without an outcome, or silence. These are unit tests
over a scripted journal and clock; the real command line, with a fake
``journalctl`` on ``PATH``, is exercised in ``test_codegraph_fixture_behaviour.py``.

Run with::

    uv run pytest tests/test_codegraph_fixture_liveness.py
"""

from __future__ import annotations

import collections.abc as cabc
import json
import subprocess
import types

import pytest
from codegraph_fixture_world import (
    INVOCATION,
    Script,
    fake_timing,
    load_scenario_module,
)


@pytest.fixture(name="liveness", scope="module")
def liveness_fixture() -> types.ModuleType:
    """Return the liveness reader module."""
    return load_scenario_module("codegraph_fixture_liveness")


def _journal_runner(answers: dict[str, str]) -> cabc.Callable[..., str]:
    """Answer journalctl by the distinguishing argument of the query.

    Returns
    -------
    collections.abc.Callable
        A journal with the reader's ``(argv, timeout_seconds)`` signature.
    """

    def run(argv: list[str], timeout_seconds: float = 5.0) -> str:
        """Answer one journalctl invocation."""
        del timeout_seconds
        key = "indexed" if any(a.startswith("_SYSTEMD") for a in argv) else "unit"
        return answers.get(key, "")

    return run


def _record(message: object, **fields: str) -> str:
    """Render one journalctl JSON record.

    Returns
    -------
    str
        The record as one JSON line.
    """
    return json.dumps({"MESSAGE": message, **fields})


def _read(liveness: types.ModuleType, journal: cabc.Callable[..., str]) -> list[str]:
    """Read the outcome on a fake clock.

    Returns
    -------
    list[str]
        The outcome lines.
    """
    environment = liveness.Environment(journal, fake_timing().timing)
    return liveness.read_outcome(INVOCATION, 100, environment)


def test_the_indexed_outcome_is_returned(liveness: types.ModuleType) -> None:
    """The invocation-indexed query answering is the normal path."""
    journal = _journal_runner({
        "indexed": _record(
            "outcome=healthy attempt=1", _SYSTEMD_INVOCATION_ID=INVOCATION
        )
    })

    outcome = _read(liveness, journal)

    assert outcome == ["outcome=healthy attempt=1"], f"unexpected outcome {outcome!r}"


def test_the_structured_fallback_accepts_the_matching_invocation(
    liveness: types.ModuleType,
) -> None:
    """An empty indexed query falls back to this run's unit-scoped record."""
    unit = "\n".join([
        _record("outcome=healthy attempt=1", _SYSTEMD_INVOCATION_ID=INVOCATION),
        _record("outcome=restarted", _SYSTEMD_INVOCATION_ID="f" * 32),
    ])

    outcome = _read(liveness, _journal_runner({"unit": unit}))

    assert outcome == ["outcome=healthy attempt=1"], f"unexpected outcome {outcome!r}"


def test_the_fallback_decodes_byte_list_messages(liveness: types.ModuleType) -> None:
    """Journald encodes unusual messages as byte arrays; they still match."""
    unit = _record(list(b"outcome=healthy attempt=1"), INVOCATION_ID=INVOCATION)

    outcome = _read(liveness, _journal_runner({"unit": unit}))

    assert outcome == ["outcome=healthy attempt=1"], f"unexpected outcome {outcome!r}"


def test_a_stale_outcome_from_another_invocation_is_rejected(
    liveness: types.ModuleType,
) -> None:
    """Only a previous run's outcome in the journal must still be a failure."""
    unit = _record("outcome=healthy attempt=1", _SYSTEMD_INVOCATION_ID="e" * 32)

    with pytest.raises(liveness.MissingOutcomeError, match="no outcome= record"):
        _read(liveness, _journal_runner({"unit": unit}))


def test_a_record_without_an_outcome_is_not_one(liveness: types.ModuleType) -> None:
    """Systemd's own lines for the invocation do not count as the outcome."""
    unit = _record("Finished CodeGraph liveness.", INVOCATION_ID=INVOCATION)

    with pytest.raises(liveness.MissingOutcomeError, match="no outcome= record"):
        _read(liveness, _journal_runner({"unit": unit}))


def test_a_missing_outcome_names_the_invocation_and_reason(
    liveness: types.ModuleType,
) -> None:
    """The failure is structured: it carries the ID and why nothing was found."""
    with pytest.raises(liveness.MissingOutcomeError) as raised:
        _read(liveness, _journal_runner({}))

    assert raised.value.invocation_id == INVOCATION, "the invocation must be carried"
    assert "no matching record" in raised.value.reason, raised.value.reason


def test_an_outcome_that_is_indexed_late_is_found(liveness: types.ModuleType) -> None:
    """The reader retries within its bounded interval."""
    answers = Script(
        "", "", _record("outcome=healthy attempt=1", _SYSTEMD_INVOCATION_ID=INVOCATION)
    )

    def journal(argv: list[str], timeout_seconds: float = 5.0) -> str:
        """Index the outcome only on the third indexed query."""
        del timeout_seconds
        return answers() if any(a.startswith("_SYSTEMD") for a in argv) else ""

    outcome = _read(liveness, journal)

    assert outcome == ["outcome=healthy attempt=1"], f"unexpected outcome {outcome!r}"


def test_the_journal_window_starts_before_the_run(liveness: types.ModuleType) -> None:
    """The fallback's ``--since`` is the run's start minus the safety margin."""
    seen: list[list[str]] = []

    def journal(argv: list[str], timeout_seconds: float = 5.0) -> str:
        """Record the query and answer nothing."""
        del timeout_seconds
        seen.append(argv)
        return ""

    with pytest.raises(liveness.MissingOutcomeError):
        _read(liveness, journal)

    assert liveness.SINCE_MARGIN_SECONDS > 0, "the window must start before the run"
    expected = f"--since=@{100 - liveness.SINCE_MARGIN_SECONDS}"
    assert any(expected in argv for argv in seen), f"no {expected} in {seen!r}"


def test_an_empty_invocation_id_is_rejected(liveness: types.ModuleType) -> None:
    """Without an ID nothing can be attributed, so nothing is read."""
    with pytest.raises(RuntimeError, match="no InvocationID"):
        liveness.read_outcome(
            " ", 100, liveness.Environment(_journal_runner({}), fake_timing().timing)
        )


def test_a_hung_journalctl_is_a_missing_outcome_with_a_named_cause(
    liveness: types.ModuleType,
) -> None:
    """A journalctl timeout is a failed read, not a traceback."""

    def hung(argv: list[str], _timeout_seconds: float = 5.0) -> str:
        """Time out like a wedged journald."""
        raise subprocess.TimeoutExpired(argv, 5)

    with pytest.raises(liveness.MissingOutcomeError, match="timed out"):
        _read(liveness, hung)


@pytest.mark.parametrize("query_cost", [4.0, 4.6])
def test_the_whole_read_stays_within_its_deadline(
    liveness: types.ModuleType, query_cost: float
) -> None:
    """Queries and sleeps are capped by the time left, with no slack.

    At 4.6 s a query the first attempt ends at 9.2 s of the 10 s bound, which is
    where sleeping a full interval would overrun it.
    """
    world = fake_timing()

    def slow(argv: list[str], timeout_seconds: float = 5.0) -> str:
        """Spend *query_cost*, or the cap if it is lower, then answer nothing."""
        del argv
        world.clock["now"] += min(query_cost, timeout_seconds)
        return ""

    with pytest.raises(liveness.MissingOutcomeError):
        liveness.read_outcome(INVOCATION, 100, liveness.Environment(slow, world.timing))

    assert world.clock["now"] <= liveness.READ_TIMEOUT_SECONDS + 1e-9, (
        f"read ran {world.clock['now']}s past a {liveness.READ_TIMEOUT_SECONDS}s bound"
    )


def test_main_prints_a_found_outcome_and_returns_zero(
    liveness: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A readable outcome is printed for Ansible to assert on."""
    monkeypatch.setattr(
        liveness,
        "query_journal",
        _journal_runner({
            "indexed": _record(
                "outcome=healthy attempt=1", _SYSTEMD_INVOCATION_ID=INVOCATION
            )
        }),
    )

    status = liveness.main([INVOCATION, "100"], timing=fake_timing().timing)

    assert status == 0, f"a found outcome must exit 0; got {status}"
    assert capsys.readouterr().out == "outcome=healthy attempt=1\n", "wrong stdout"


def test_main_reports_a_hung_journalctl_with_diagnostics(
    liveness: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A journalctl timeout exits 1, names the cause and adds guest evidence."""

    def hung(argv: list[str], _timeout_seconds: float = 5.0) -> str:
        """Time out like a wedged journald."""
        raise subprocess.TimeoutExpired(argv, 5)

    monkeypatch.setattr(liveness, "query_journal", hung)
    monkeypatch.setattr(liveness, "diagnostics", lambda _units: "[diagnostics]")

    status = liveness.main([INVOCATION, "100"], timing=fake_timing().timing)

    err = capsys.readouterr().err
    assert status == 1, f"a hung journalctl must exit 1; got {status}"
    assert "timed out" in err, f"the cause must be named; got {err!r}"
    assert "[diagnostics]" in err, f"guest evidence must follow; got {err!r}"


def test_main_rejects_malformed_arguments(
    liveness: types.ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bad arguments exit 1 without a traceback."""
    status = liveness.main(["only-one"], timing=fake_timing().timing)

    assert status == 1, f"malformed arguments must exit 1; got {status}"
    assert "codegraph-fixture-liveness" in capsys.readouterr().err, "must say who"
