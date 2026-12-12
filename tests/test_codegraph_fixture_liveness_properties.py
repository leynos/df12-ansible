"""Property tests for which journal records count as the liveness run's own.

The reader may return an outcome line only when its record names this run's
invocation in every field that names one, or names none and came from the run's
own PID no earlier than the run's start, checked on each record, on a stream
that has an ID and is the one that could be the run's. Any other invocation, a
disagreement between the two fields, a different PID, an earlier timestamp, a
missing stream ID, a stream seen under another invocation or an ambiguous
choice of streams rejects it.

Run with::

    uv run pytest tests/test_codegraph_fixture_liveness_properties.py
"""

from __future__ import annotations

import json

import pytest
from codegraph_fixture_world import (
    ENGINE_PID,
    INVOCATION,
    OTHER_PID,
    fake_timing,
    load_scenario_module,
    ownership,
)
from hypothesis import given, settings
from hypothesis import strategies as st

LIVENESS = load_scenario_module("codegraph_fixture_liveness")
OTHER_INVOCATION = "f" * 32
RUN_START_USEC = 500_000
_ids = st.sampled_from([INVOCATION, OTHER_INVOCATION, None])
_message_forms = st.sampled_from(["str", "bytes"])
_streams = st.sampled_from(["s1", "s2", "s3", None])
_records = st.lists(
    st.tuples(
        _ids,
        _ids,
        st.booleans(),
        _message_forms,
        st.integers(min_value=0, max_value=10**6),
        st.sampled_from([ENGINE_PID, OTHER_PID]),
        _streams,
    ),
    max_size=12,
)
type Generated = tuple[object, object, bool, str, int, int, str | None]


def _named(record: Generated) -> set[object]:
    """Collect the invocation IDs a generated record names.

    Returns
    -------
    set[object]
        Zero, one or two values.
    """
    return {record[0], record[1]} - {None}


def _qualifies(record: Generated) -> bool:
    """Say whether an unattributed record is from the run's PID, in time.

    Returns
    -------
    bool
        True when it names no invocation, has a stream, and has the run's PID
        and a timestamp no earlier than the run's start.
    """
    return (
        not _named(record)
        and record[6] is not None
        and record[5] == ENGINE_PID
        and record[4] >= RUN_START_USEC
    )


def _admitted_streams(records: list[Generated]) -> set[str | None]:
    """State independently which streams may hold the run's unattributed lines.

    Returns
    -------
    set[str or None]
        Streams admitted by the rule in the module docstring.
    """
    foreign = {r[6] for r in records if _named(r) - {INVOCATION}}
    own = {r[6] for r in records if _named(r) == {INVOCATION}} - foreign - {None}
    if own:
        return own
    candidates = {r[6] for r in records if _qualifies(r)} - foreign
    return candidates if len(candidates) == 1 else set()


def _expected_outcomes(records: list[Generated]) -> list[str]:
    """List the outcome texts the reader must return, in record order.

    Returns
    -------
    list[str]
        One text per accepted outcome record.
    """
    admitted = _admitted_streams(records)
    return [
        _text(record, index)
        for index, record in enumerate(records)
        if record[2]
        and (
            _named(record) == {INVOCATION}
            if _named(record)
            else _qualifies(record) and record[6] in admitted
        )
    ]


def _text(record: Generated, index: int) -> str:
    """Name a generated record's message text.

    Returns
    -------
    str
        An outcome line for outcome records, else another line.
    """
    return f"outcome=healthy attempt={index}" if record[2] else f"Finished {index}"


def _render(record: Generated, index: int) -> tuple[str, str]:
    """Render a generated record as a journal JSON line.

    Returns
    -------
    tuple[str, str]
        The JSON line and its outcome text (a non-outcome line has other text).
    """
    indexed, plain, _has_outcome, form, timestamp, pid, stream = record
    text = _text(record, index)
    message: object = list(text.encode()) if form == "bytes" else text
    fields = {"__MONOTONIC_TIMESTAMP": str(timestamp), "_PID": str(pid)}
    for name, value in (
        ("_SYSTEMD_INVOCATION_ID", indexed),
        ("INVOCATION_ID", plain),
        ("_STREAM_ID", stream),
    ):
        if value is not None:
            fields[name] = str(value)
    return json.dumps({"MESSAGE": message, **fields}), text


def _read_all(records: list[Generated]) -> list[str]:
    """Read through a journal holding *records*, with this run's facts and history.

    Returns
    -------
    list[str]
        The outcome lines the reader returns.
    """
    lines = [_render(record, index)[0] for index, record in enumerate(records)]

    def journal(argv: list[str], _timeout_seconds: float) -> str:
        """Answer the indexed query empty and the unit query with the records."""
        return "" if any(a.startswith("_SYSTEMD") for a in argv) else "\n".join(lines)

    environment = LIVENESS.Environment(
        journal,
        fake_timing().timing,
        run_facts=lambda _i, _t: LIVENESS.RunFacts(ENGINE_PID, RUN_START_USEC),
        ownership=ownership([(INVOCATION, ENGINE_PID)]),
    )
    return LIVENESS.read_outcome(INVOCATION, 100, environment)


@settings(max_examples=300, deadline=None)
@given(records=_records)
def test_read_outcome_returns_only_this_runs_outcome_lines(
    records: list[Generated],
) -> None:
    """Whatever the journal holds, only the run's one outcome line comes back.

    No matching line is a missing outcome, and several are a duplicate that
    names every matching line.
    """
    expected = _expected_outcomes(records)
    if not expected:
        with pytest.raises(LIVENESS.MissingOutcomeError):
            _read_all(records)
        return
    if len(expected) > 1:
        with pytest.raises(LIVENESS.DuplicateOutcomeError) as caught:
            _read_all(records)
        assert caught.value.lines == expected, (
            f"expected {expected!r}, got {caught.value.lines!r}"
        )
        return
    found = _read_all(records)
    assert found == expected, f"expected {expected!r}, got {found!r}"
