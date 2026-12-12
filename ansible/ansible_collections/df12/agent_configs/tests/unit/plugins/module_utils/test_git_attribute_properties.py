"""Property tests for query coalescing and protocol correlation.

Two invariants hold for every well-formed request, so they are generated rather
than sampled: coalescing loses and duplicates no requested pair and keeps each
query's paths in caller order, and a well-formed Git answer yields exactly one
observation per requested pair while an answer that drops or reorders a record
is rejected. The named examples for both contracts live in
``test_git_attributes`` and ``test_git_attribute_protocol``.
"""

from __future__ import annotations

import os

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.git_attribute_protocol import (
    group_observations,
    interpret_value,
    parse_check_attr,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.git_attributes import (
    AttributeQuery,
    GitAttributeError,
    coalesce_queries,
)
from hypothesis import assume, given
from hypothesis import strategies as st

# A path segment may hold the separators a line- or space-based protocol would
# lose, but never a slash (which would join segments) or a NUL (which would end
# the record).
_SEGMENT = st.text(
    alphabet=st.characters(exclude_categories=("Cs",), exclude_characters="/\0"),
    min_size=1,
    max_size=6,
)
_ATTRIBUTE = st.from_regex(r"[A-Za-z][A-Za-z0-9_.-]{0,6}", fullmatch=True)
# Values, like segments, exclude lone surrogates: Git's output is bytes, and
# `os.fsencode` cannot encode a surrogate such as U+D800 to stand in for it.
_VALUE = st.one_of(
    st.sampled_from(("set", "unset", "unspecified", "weave", "")),
    st.text(
        alphabet=st.characters(exclude_categories=("Cs",), exclude_characters="\0"),
        max_size=6,
    ),
)
_REPOSITORIES = ("/w", "/other", "/third")


@st.composite
def _requested_queries(draw: st.DrawFn) -> list[AttributeQuery]:
    """Draw a request whose paths are unique across every query.

    Returns
    -------
    list[AttributeQuery]
        Queries with unique identities and globally unique paths, so the
        duplicate-path rule cannot reject the generated request.
    """
    repositories = draw(
        st.lists(st.sampled_from(_REPOSITORIES), min_size=1, max_size=4)
    )
    queries: list[AttributeQuery] = []
    offset = 0
    for index, repository in enumerate(repositories):
        attributes = draw(st.lists(_ATTRIBUTE, min_size=1, max_size=3, unique=True))
        path_count = draw(st.integers(min_value=1, max_value=4))
        paths = tuple(
            f"p{offset + step}/{draw(_SEGMENT)}" for step in range(path_count)
        )
        offset += path_count
        queries.append(
            AttributeQuery(
                query_id=f"q{index}",
                repository=repository,
                paths=paths,
                attributes=tuple(attributes),
            )
        )
    return queries


def _encode(fields: list[tuple[str, str, str]]) -> bytes:
    """Encode protocol triples as Git's NUL-delimited output."""
    return b"".join(
        os.fsencode(path)
        + b"\0"
        + attribute.encode()
        + b"\0"
        + os.fsencode(value)
        + b"\0"
        for path, attribute, value in fields
    )


@given(_requested_queries())
def test_coalescing_keeps_every_requested_pair_exactly_once(
    queries: list[AttributeQuery],
) -> None:
    """Grouping must neither lose nor duplicate a path and attribute pair."""
    requested = [
        (query.query_id, query.repository, path, attribute)
        for query in queries
        for path in query.paths
        for attribute in query.attributes
    ]
    grouped = [
        (query_id, group.repository, path, attribute)
        for group in coalesce_queries(queries)
        for query_id, path in group.slots
        for attribute in group.attributes
    ]

    assert sorted(grouped) == sorted(requested), (
        "every requested pair must appear exactly once across the groups"
    )


@given(_requested_queries())
def test_coalescing_keeps_each_query_with_the_group_that_matches_it(
    queries: list[AttributeQuery],
) -> None:
    """A group holds exactly the queries sharing its repository and attributes."""
    for group in coalesce_queries(queries):
        members = [
            query
            for query in queries
            if query.repository == group.repository
            and query.attributes == group.attributes
        ]
        assert list(group.slots) == [
            (query.query_id, path) for query in members for path in query.paths
        ], "a group's slots must be its member queries' paths in caller order"


@given(_requested_queries(), st.data())
def test_a_complete_answer_yields_one_observation_per_requested_pair(
    queries: list[AttributeQuery], data: st.DataObject
) -> None:
    """A well-formed answer produces one correlated observation per pair."""
    group = coalesce_queries(queries)[0]
    values = {
        (path, attribute): data.draw(_VALUE)
        for path in group.paths
        for attribute in group.attributes
    }
    stdout = _encode([
        (path, attribute, values[path, attribute])
        for path in group.paths
        for attribute in group.attributes
    ])

    observations = group_observations(group, parse_check_attr(stdout, group=group))

    assert [
        (item.query_id, item.path, item.attribute, item.state, item.value)
        for item in observations
    ] == [
        (query_id, path, attribute, *interpret_value(values[path, attribute]))
        for query_id, path in group.slots
        for attribute in group.attributes
    ], "observations must correlate every slot and attribute with its answer"


@given(_requested_queries(), st.data())
def test_an_answer_that_drops_or_reorders_a_record_is_rejected(
    queries: list[AttributeQuery], data: st.DataObject
) -> None:
    """A truncated or reordered answer must never degrade to a wrong state."""
    group = coalesce_queries(queries)[0]
    records = [
        (path, attribute, f"value-{path!r}-{attribute}")
        for path in group.paths
        for attribute in group.attributes
    ]
    damage = data.draw(st.sampled_from(("drop", "reorder")))
    if damage == "reorder":
        assume(len(records) >= 2)
        records[0], records[1] = records[1], records[0]
    else:
        records.pop(0)

    with pytest.raises(GitAttributeError):
        parse_check_attr(_encode(records), group=group)
