"""Unit tests for what the liveness reader refuses, and what it still keeps.

A refused unattributed candidate must never be admitted, yet refusing it must
not discard an outcome the invocation index already attributed to the run. A
read must also refuse a time bound that can never expire.

Run with::

    uv run pytest tests/test_codegraph_fixture_liveness_refusals.py
"""

from __future__ import annotations

import json
import types

import pytest
from codegraph_fixture_world import (
    INVOCATION,
    fake_timing,
    load_scenario_module,
    ownership,
)

PID = 8083
START_USEC = 5_000_000
EARLIER = "e" * 32
OUTCOME = "outcome=healthy attempt=1"
# Upper bound on journal queries in any test here; a reader that keeps asking
# is not honouring its deadline, so the test fails rather than spinning.
_MAX_QUERIES = 50


@pytest.fixture(name="liveness", scope="module")
def liveness_fixture() -> types.ModuleType:
    """Return the liveness reader module."""
    return load_scenario_module("codegraph_fixture_liveness")


def _bounded_journal(indexed: list[str], unit: list[str]) -> object:
    """Answer each query path with scripted records; fail after too many queries.

    Returns
    -------
    object
        A journal callable.
    """
    calls = {"count": 0}

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Answer the indexed or the unit query."""
        del timeout_seconds
        calls["count"] += 1
        if calls["count"] > _MAX_QUERIES:
            pytest.fail(f"the reader made more than {_MAX_QUERIES} queries")
        is_indexed = any(arg.startswith("_SYSTEMD") for arg in argv)
        return "\n".join(indexed if is_indexed else unit)

    return journal


def _record(message: str, **fields: str) -> str:
    """Render one journal JSON record from the run's PID after it started.

    Returns
    -------
    str
        One JSON line.
    """
    base = {
        "MESSAGE": message,
        "_PID": str(PID),
        "_STREAM_ID": "s1",
        "__MONOTONIC_TIMESTAMP": str(START_USEC + 10),
    }
    return json.dumps({**base, **fields})


def _reused_pid_environment(
    liveness: types.ModuleType, indexed: list[str], unit: list[str]
) -> object:
    """Build a read whose ledger shows an earlier run with this run's PID.

    Returns
    -------
    object
        The reader's ``Environment``.
    """
    return liveness.Environment(
        _bounded_journal(indexed, unit),
        fake_timing().timing,
        run_facts=lambda _i, _t: liveness.RunFacts(PID, START_USEC),
        ownership=ownership([(EARLIER, PID), (INVOCATION, PID)]),
    )


def test_a_refused_unit_candidate_keeps_the_indexed_outcome(
    liveness: types.ModuleType,
) -> None:
    """The index's attributed line survives a refused PID-only candidate."""
    attributed = _record(
        OUTCOME, _SYSTEMD_INVOCATION_ID=INVOCATION, INVOCATION_ID=INVOCATION
    )
    candidate = _record("outcome=restarted attempt=2")
    environment = _reused_pid_environment(liveness, [attributed], [candidate])

    found = liveness.read_outcome(INVOCATION, 100, environment)

    assert found == [OUTCOME], f"the refused candidate must not count: {found!r}"


def test_a_sole_refused_candidate_still_fails_closed(
    liveness: types.ModuleType,
) -> None:
    """With nothing attributed, a reused PID is still no outcome."""
    environment = _reused_pid_environment(liveness, [], [_record(OUTCOME)])

    with pytest.raises(liveness.MissingOutcomeError, match="PID ownership"):
        liveness.read_outcome(INVOCATION, 100, environment)


@pytest.mark.parametrize("timeout", [float("inf"), float("nan"), float("-inf")])
def test_a_time_bound_that_cannot_expire_is_refused_before_any_query(
    liveness: types.ModuleType, timeout: float
) -> None:
    """``inf`` never expires and ``nan`` never compares; neither may be polled."""
    environment = liveness.Environment(
        _bounded_journal([], []), fake_timing().timing, timeout_seconds=timeout
    )

    with pytest.raises(ValueError, match="finite"):
        liveness.read_outcome(INVOCATION, 100, environment)


@pytest.mark.parametrize("text", ["inf", "nan"])
def test_the_command_line_refuses_a_non_finite_timeout(
    liveness: types.ModuleType,
    text: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``main`` exits 1 naming the bound, without querying the journal."""
    # Bounded stand-ins, so a reader that polls anyway fails instead of looping.
    monkeypatch.setattr(liveness, "query_journal", _bounded_journal([], []))
    monkeypatch.setattr(liveness, "systemd_run_facts", lambda _i, _t: None)

    status = liveness.main([INVOCATION, "100", text], timing=fake_timing().timing)

    captured = capsys.readouterr()
    assert status == 1, f"exit status {status}"
    assert not captured.out, f"stdout should stay empty: {captured.out!r}"
    assert "finite" in captured.err, f"the cause is not named: {captured.err!r}"
