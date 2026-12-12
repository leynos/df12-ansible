"""Unit tests for stream identity in unattributed liveness records.

A journald stdout record is bound to one stream connection, and its
``_STREAM_ID`` is that connection's identity. The oneshot prints a single line,
so no earlier record of the run can vouch for its stream; the reader instead
rejects a stream already seen under another invocation and fails closed when
more than one stream could be the run's own.

Run with::

    uv run pytest tests/test_codegraph_fixture_liveness_streams.py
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
OTHER = "e" * 32


@pytest.fixture(name="liveness", scope="module")
def liveness_fixture() -> types.ModuleType:
    """Return the liveness reader module."""
    return load_scenario_module("codegraph_fixture_liveness")


def _record(message: str, **fields: str) -> str:
    """Render one journal JSON record stamped after the run started.

    Returns
    -------
    str
        One JSON line.
    """
    base = {"MESSAGE": message, "__MONOTONIC_TIMESTAMP": str(START_USEC + 10)}
    return json.dumps({**base, **fields})


def _read(liveness: types.ModuleType, *records: str) -> list[str]:
    """Read the outcome from unit *records* with the run's facts scripted.

    Returns
    -------
    list[str]
        The outcome lines.
    """

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Answer the indexed query empty and the unit query with the records."""
        del timeout_seconds
        return "" if any(a.startswith("_SYSTEMD") for a in argv) else "\n".join(records)

    environment = liveness.Environment(
        journal,
        fake_timing().timing,
        run_facts=lambda _i, _t: liveness.RunFacts(PID, START_USEC),
        ownership=ownership([(INVOCATION, PID)]),
    )
    return liveness.read_outcome(INVOCATION, 100, environment)


def test_a_lone_unattributed_stream_from_the_run_process_is_accepted(
    liveness: types.ModuleType,
) -> None:
    """The late single-line stream is still found."""
    late = _record("outcome=healthy attempt=1", _PID=str(PID), _STREAM_ID="s1")

    assert _read(liveness, late) == ["outcome=healthy attempt=1"], "must be accepted"


def test_a_stream_already_seen_under_another_invocation_is_rejected(
    liveness: types.ModuleType,
) -> None:
    """A stream is one process's connection; it cannot become this run's."""
    earlier = _record(
        "outcome=healthy attempt=1", _PID=str(PID), _STREAM_ID="s1", INVOCATION_ID=OTHER
    )
    reused = _record("outcome=healthy attempt=2", _PID=str(PID), _STREAM_ID="s1")

    with pytest.raises(liveness.MissingOutcomeError):
        _read(liveness, earlier, reused)


def test_two_distinct_candidate_streams_fail_closed(
    liveness: types.ModuleType,
) -> None:
    """Which stream is ours is unknowable, so neither is accepted."""
    first = _record("outcome=healthy attempt=1", _PID=str(PID), _STREAM_ID="s1")
    second = _record("outcome=healthy attempt=2", _PID=str(PID), _STREAM_ID="s2")

    with pytest.raises(liveness.MissingOutcomeError):
        _read(liveness, first, second)


def test_several_lines_of_one_stream_are_not_one_outcome(
    liveness: types.ModuleType,
) -> None:
    """Both lines belong to the run, so the run has no single outcome."""
    one = _record("outcome=healthy attempt=1", _PID=str(PID), _STREAM_ID="s1")
    two = _record("outcome=restarted attempt=2", _PID=str(PID), _STREAM_ID="s1")

    with pytest.raises(liveness.DuplicateOutcomeError) as caught:
        _read(liveness, one, two)

    assert caught.value.lines == [
        "outcome=healthy attempt=1",
        "outcome=restarted attempt=2",
    ], f"both lines of the one stream belong to the run: {caught.value.lines!r}"


def test_an_attributed_record_of_this_run_vouches_for_its_stream(
    liveness: types.ModuleType,
) -> None:
    """Once the stream carried this run's ID, its unattributed lines count."""
    vouching = _record(
        "starting", _PID=str(PID), _STREAM_ID="s1", _SYSTEMD_INVOCATION_ID=INVOCATION
    )
    late = _record("outcome=healthy attempt=1", _PID=str(PID), _STREAM_ID="s1")
    other = _record("outcome=healthy attempt=2", _PID=str(PID), _STREAM_ID="s2")

    found = _read(liveness, vouching, late, other)
    assert found == ["outcome=healthy attempt=1"], f"got {found!r}"


def _stdout(message: str, **fields: str) -> str:
    """Render one stdout-stream record, stamped after the run began.

    Returns
    -------
    str
        One JSON line.
    """
    return _record(message, _PID=str(PID), _STREAM_ID="s1", **fields)


@pytest.mark.parametrize(
    "bad",
    [
        {"_PID": "9999"},
        {"__MONOTONIC_TIMESTAMP": str(START_USEC - 1)},
        {"__MONOTONIC_TIMESTAMP": ""},
    ],
)
def test_each_accepted_record_is_checked_not_only_the_one_that_chose_the_stream(
    liveness: types.ModuleType, bad: dict[str, str]
) -> None:
    """A qualifying line selects the stream; a sibling outcome must qualify too."""
    qualifying = _stdout("starting")
    sibling = json.dumps({
        "MESSAGE": "outcome=healthy attempt=1",
        "_PID": str(PID),
        "_STREAM_ID": "s1",
        "__MONOTONIC_TIMESTAMP": str(START_USEC + 10),
        **bad,
    })

    with pytest.raises(liveness.MissingOutcomeError):
        _read(liveness, qualifying, sibling)


def test_an_unattributed_record_without_a_stream_id_is_rejected(
    liveness: types.ModuleType,
) -> None:
    """Real stdout records carry _STREAM_ID, so its absence is not acceptable."""
    bare = _record("outcome=healthy attempt=1", _PID=str(PID))

    with pytest.raises(liveness.MissingOutcomeError):
        _read(liveness, bare)
