"""Check that malformed telemetry is rejected without raising.

The companions and the report history read decoded, untrusted documents. Their
validators must answer a boolean (or raise their own lookup error) for any
input, never an incidental ``TypeError`` from a field access.
"""

from __future__ import annotations

import datetime as dt

import pytest
from hypothesis import given
from hypothesis import strategies as st
from lody_diagnostics_import import load

MODULES = load(
    "lody_session_report_history",
    "lody_session_report_lody",
)
HISTORY = MODULES["lody_session_report_history"]
LODY = MODULES["lody_session_report_lody"]

JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8),
    lambda children: (
        st.lists(children, max_size=3)
        | st.dictionaries(st.text(max_size=8), children, max_size=3)
    ),
    max_leaves=6,
)


@given(value=JSON_VALUES)
def test_history_entries_reject_unusable_documents(value: object) -> None:
    """A history document either yields a list of objects or the lookup error."""
    history = {"entries": value}
    if not isinstance(value, list):
        with pytest.raises(LODY.LodyCliError):
            HISTORY._history_entries(history)
        return

    try:
        entries = HISTORY._history_entries(history)
    except LODY.LodyCliError:
        assert not all(isinstance(entry, dict) for entry in value), (
            "only a non-object entry may make a list unusable"
        )
        return
    assert all(isinstance(entry, dict) for entry in entries), (
        "a returned entry list contains objects only"
    )


@given(value=st.one_of(st.floats(), st.integers(), st.none(), st.text(max_size=8)))
def test_timestamp_never_raises(value: object) -> None:
    """A timestamp field is either a UTC datetime or unknown."""
    result = LODY.timestamp(value)

    assert result is None or isinstance(result, dt.datetime), (
        "timestamp must return a datetime or None"
    )
    if isinstance(result, dt.datetime):
        assert result.tzinfo is not None, "a returned timestamp is timezone aware"
