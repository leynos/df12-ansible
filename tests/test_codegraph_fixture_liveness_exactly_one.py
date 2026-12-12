"""Regression tests: one liveness run yields exactly one outcome line.

The liveness oneshot logs a single ``outcome=`` line per run. Zero lines is a
missing outcome; two or more attributed to one invocation means the reading
cannot say which result the run reached, so the reader must fail and show the
invocation, every line and the ``_PID`` each came from, whichever query path
found them.

Run with::

    uv run pytest tests/test_codegraph_fixture_liveness_exactly_one.py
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
OTHER_PID = 8091
START_USEC = 5_000_000
# Upper bound on journal queries in any test here; a reader that keeps asking
# is not honouring its deadline, so the test fails rather than spinning.
_MAX_QUERIES = 50
FIRST = "outcome=healthy attempt=1"
SECOND = "outcome=restarted reason=initialize-timeout attempts=2"


@pytest.fixture(name="liveness", scope="module")
def liveness_fixture() -> types.ModuleType:
    """Return the liveness reader module."""
    return load_scenario_module("codegraph_fixture_liveness")


def _record(message: str, pid: int, **fields: str) -> str:
    """Render one journal JSON record stamped after the run started.

    Returns
    -------
    str
        One JSON line.
    """
    base = {
        "MESSAGE": message,
        "_PID": str(pid),
        "__MONOTONIC_TIMESTAMP": str(START_USEC + 10),
    }
    return json.dumps({**base, **fields})


def _environment(
    liveness: types.ModuleType, *, indexed: list[str], unit: list[str]
) -> object:
    """Build a bounded journal answering each query path with scripted records.

    Returns
    -------
    object
        The reader's ``Environment``.
    """
    calls = {"count": 0}

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Answer the indexed or unit query; fail after too many queries."""
        del timeout_seconds
        calls["count"] += 1
        if calls["count"] > _MAX_QUERIES:
            pytest.fail(f"the reader made more than {_MAX_QUERIES} queries")
        is_indexed = any(arg.startswith("_SYSTEMD") for arg in argv)
        return "\n".join(indexed if is_indexed else unit)

    return liveness.Environment(
        journal,
        fake_timing().timing,
        run_facts=lambda _i, _t: liveness.RunFacts(PID, START_USEC),
        ownership=ownership([(INVOCATION, PID)]),
    )


def _attributed(message: str, pid: int) -> str:
    """Render a record that names this run in both invocation fields.

    Returns
    -------
    str
        One JSON line.
    """
    return _record(
        message,
        pid,
        _SYSTEMD_INVOCATION_ID=INVOCATION,
        INVOCATION_ID=INVOCATION,
        _STREAM_ID="s1",
    )


def _unattributed(message: str) -> str:
    """Render a record from the run's process that names no invocation.

    Returns
    -------
    str
        One JSON line.
    """
    return _record(message, PID, _STREAM_ID="s1")


def _require_duplicate_failure(
    liveness: types.ModuleType, environment: object, pids: tuple[int, ...]
) -> None:
    """Read, and require the duplicate failure with its attribution evidence."""
    with pytest.raises(liveness.DuplicateOutcomeError) as caught:
        liveness.read_outcome(INVOCATION, 100, environment)

    error = caught.value
    assert error.invocation_id == INVOCATION, "the invocation is not named"
    assert error.lines == [FIRST, SECOND], f"lines: {error.lines!r}"
    assert error.pids == [str(pid) for pid in pids], f"PIDs: {error.pids!r}"
    text = str(error)
    for evidence in (INVOCATION, FIRST, SECOND, *(f"_PID={pid}" for pid in pids)):
        assert evidence in text, f"{evidence!r} missing from {text!r}"


def test_two_lines_on_the_indexed_path_fail_with_evidence(
    liveness: types.ModuleType,
) -> None:
    """Two attributed outcome lines for one invocation are not one outcome."""
    records = [_attributed(FIRST, PID), _attributed(SECOND, OTHER_PID)]
    environment = _environment(liveness, indexed=records, unit=records)

    _require_duplicate_failure(liveness, environment, (PID, OTHER_PID))


def test_two_lines_on_the_unattributed_stream_fail_with_evidence(
    liveness: types.ModuleType,
) -> None:
    """The PID fallback is held to the same exactly-one rule."""
    records = [_unattributed(FIRST), _unattributed(SECOND)]
    environment = _environment(liveness, indexed=[], unit=records)

    _require_duplicate_failure(liveness, environment, (PID, PID))


def test_one_line_is_still_the_outcome(liveness: types.ModuleType) -> None:
    """Exactly one attributed line is returned as before."""
    records = [_attributed(FIRST, PID)]
    environment = _environment(liveness, indexed=records, unit=records)

    found = liveness.read_outcome(INVOCATION, 100, environment)

    assert found == [FIRST], f"got {found!r}"


def _unindexed(message: str, pid: int) -> str:
    """Render a record naming this run only in ``INVOCATION_ID``.

    The indexed query matches ``_SYSTEMD_INVOCATION_ID`` alone, so only the
    unit query can find this record, yet it is attributed to the run.

    Returns
    -------
    str
        One JSON line.
    """
    return _record(message, pid, INVOCATION_ID=INVOCATION, _STREAM_ID="s1")


def test_a_second_line_only_the_unit_query_finds_fails_with_evidence(
    liveness: types.ModuleType,
) -> None:
    """Exactly one holds across both query paths, not per path."""
    indexed = _attributed(FIRST, PID)
    environment = _environment(
        liveness,
        indexed=[indexed],
        unit=[indexed, _unindexed(SECOND, OTHER_PID)],
    )

    _require_duplicate_failure(liveness, environment, (PID, OTHER_PID))


def test_a_second_unattributed_line_beside_an_indexed_one_fails(
    liveness: types.ModuleType,
) -> None:
    """The PID fallback still counts when the indexed query found a line."""
    indexed = _attributed(FIRST, PID)
    environment = _environment(
        liveness, indexed=[indexed], unit=[indexed, _unattributed(SECOND)]
    )

    _require_duplicate_failure(liveness, environment, (PID, PID))


@pytest.mark.parametrize("cursor", [None, "s=1;i=2a;b=3;m=4;t=5;x=6"])
def test_one_record_seen_on_both_paths_counts_once(
    liveness: types.ModuleType, cursor: str | None
) -> None:
    """The same journal entry from both queries is one line, not a duplicate."""
    extra = {} if cursor is None else {"__CURSOR": cursor}
    record = _record(
        FIRST,
        PID,
        _SYSTEMD_INVOCATION_ID=INVOCATION,
        INVOCATION_ID=INVOCATION,
        _STREAM_ID="s1",
        **extra,
    )
    environment = _environment(liveness, indexed=[record], unit=[record])

    found = liveness.read_outcome(INVOCATION, 100, environment)

    assert found == [FIRST], f"got {found!r}"


def test_entries_with_distinct_cursors_are_distinct_records(
    liveness: types.ModuleType,
) -> None:
    """Only the cursor differs, so only the cursor can tell the entries apart.

    A merge that ignored ``__CURSOR`` and compared payloads would collapse
    these into one line; they are two journal entries and so two outcomes.
    """
    payload = json.loads(_attributed(FIRST, PID))
    one = json.dumps({**payload, "__CURSOR": "c1"})
    two = json.dumps({**payload, "__CURSOR": "c2"})
    environment = _environment(liveness, indexed=[one], unit=[one, two])

    with pytest.raises(liveness.DuplicateOutcomeError) as caught:
        liveness.read_outcome(INVOCATION, 100, environment)

    assert caught.value.lines == [FIRST, FIRST], f"lines: {caught.value.lines!r}"
    assert caught.value.pids == [str(PID), str(PID)], f"PIDs: {caught.value.pids!r}"
