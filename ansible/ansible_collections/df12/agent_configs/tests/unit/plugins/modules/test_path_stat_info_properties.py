"""Hypothesis property tests for the batched path observation module.

The sibling suite names the malformed cases. These properties generalise the
two contracts a verifier relies on: a request is either accepted whole or
rejected with a type or value error before any path is touched, and observing
an unchanged file twice gives the same answer while a content change moves the
checksum.
"""

from __future__ import annotations

import typing as typ
from unittest import mock

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import path_stat_info
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from pathlib import Path

_SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False),
    st.text(max_size=12),
)
_JSON = st.recursive(
    _SCALARS,
    lambda inner: st.one_of(
        st.lists(inner, max_size=3),
        st.dictionaries(st.text(max_size=6), inner, max_size=3),
    ),
    max_leaves=8,
)
_FIXTURE_SETTINGS = settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


@settings(max_examples=100, deadline=None)
@given(entry=_JSON, index=st.integers(min_value=0, max_value=20))
def test_a_request_entry_is_accepted_whole_or_rejected_with_a_known_error(
    entry: object, index: int
) -> None:
    """Return an absolute path and a flag, or raise only TypeError or ValueError."""
    try:
        path, follow = path_stat_info.parse_request(entry, index)
    except (TypeError, ValueError):
        return

    assert path.is_absolute(), "an accepted path is absolute"
    assert isinstance(follow, bool), "an accepted follow flag is a boolean"


@settings(max_examples=60, deadline=None)
@given(
    good=st.lists(st.just("/"), max_size=3),
    bad=_JSON.filter(lambda value: not isinstance(value, (str, dict))),
)
def test_a_rejected_vector_observes_nothing(good: list[str], bad: object) -> None:
    """Validate every entry before the first path is examined."""
    params = {"paths": [*good, bad], "detail": False, "checksum": False}

    with (
        mock.patch.object(path_stat_info, "observe") as observe,
        pytest.raises((TypeError, ValueError)),
    ):
        path_stat_info.observe_all(typ.cast("typ.Any", params))

    assert observe.call_count == 0, "no path was observed after a validation failure"


@_FIXTURE_SETTINGS
@given(first=st.binary(max_size=64), second=st.binary(max_size=64))
def test_repeat_observation_is_stable_and_a_content_change_moves_the_checksum(
    tmp_path: Path, first: bytes, second: bytes
) -> None:
    """Compare equal without a write, and differ in checksum after new content."""
    target = tmp_path / "subject.bin"
    target.write_bytes(first)
    params = typ.cast(
        "typ.Any", {"paths": [str(target)], "detail": False, "checksum": True}
    )

    before = path_stat_info.observe_all(params)
    again = path_stat_info.observe_all(params)
    target.write_bytes(second)
    after = path_stat_info.observe_all(params)

    assert before == again, "two observations with no write between them agree"
    assert (before[0]["checksum"] == after[0]["checksum"]) == (first == second), (
        "the checksum changes exactly when the content changes"
    )
