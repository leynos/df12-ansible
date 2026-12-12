"""Tests for batched Git attribute request validation and coalescing."""

from __future__ import annotations

import re

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.git_attributes import (
    AttributeQuery,
    GitAttributeError,
    coalesce_queries,
    validate_queries,
)

# The duplicate-path diagnostic is the developer-facing contract: it must name
# both query identities, the repository, the shared path and the attribute
# vector so the caller can fix the request. Pinning the whole sentence keeps
# that wording reviewable, where probing fragments would let it drift.
DUPLICATE_PATH_MESSAGE = (
    "[git-attribute] duplicate-path: queries 'first' and 'second' both "
    "request 'a.rs' in repository '/w' with attributes ['merge']"
)


def _request(
    query_id: str = "repo",
    repository: str = "/work",
    *,
    paths: tuple[str, ...] = ("a.rs",),
    attributes: tuple[str, ...] = ("merge",),
) -> AttributeQuery:
    """Return a validated-looking request for coalescing tests."""
    return AttributeQuery(
        query_id=query_id,
        repository=repository,
        paths=paths,
        attributes=attributes,
    )


def test_validate_queries_returns_the_requested_fields() -> None:
    """A well-formed request keeps its identity, repository and vectors."""
    (query,) = validate_queries([
        {
            "id": "weave",
            "repository": "/srv/repo",
            "paths": ["src/main.rs", "src/lib.rs"],
            "attributes": ["merge", "diff"],
        }
    ])

    assert (query.query_id, query.repository) == ("weave", "/srv/repo"), (
        "validate_queries must preserve the caller's identity and repository"
    )
    assert query.paths == ("src/main.rs", "src/lib.rs"), (
        "validate_queries must preserve path order"
    )
    assert query.attributes == ("merge", "diff"), (
        "validate_queries must preserve attribute order"
    )


@pytest.mark.parametrize(
    ("queries", "message"),
    [
        ("not-a-list", "queries: must be a list"),
        ([], "queries: at least one query group is required"),
        (["not-a-mapping"], "queries[0]: must be a mapping"),
        (
            [{"id": "", "repository": "/w", "paths": ["a"], "attributes": ["merge"]}],
            "queries[0].id: must be a non-empty string",
        ),
        (
            [{"id": "q", "repository": "", "paths": ["a"], "attributes": ["merge"]}],
            "queries[0].repository: must be a non-empty string",
        ),
        (
            [{"id": "q", "repository": "/w\0", "paths": ["a"], "attributes": ["m"]}],
            "queries[0].repository: must not contain a NUL byte",
        ),
        (
            [{"id": "q", "repository": "/w", "paths": [], "attributes": ["merge"]}],
            "queries[0].paths: at least one path is required",
        ),
        (
            [{"id": "q", "repository": "/w", "paths": [1], "attributes": ["m"]}],
            "queries[0].paths[0]: must be a non-empty string",
        ),
        (
            [{"id": "q", "repository": "/w", "paths": ["a"], "attributes": []}],
            "queries[0].attributes: at least one attribute is required",
        ),
        (
            [{"id": "q", "repository": "/w", "paths": ["a"], "attributes": ["a b"]}],
            "queries[0].attributes: 'a b' is not a valid Git attribute name",
        ),
        (
            [{"id": "q", "repository": "/w", "paths": ["a"], "attributes": ["-x"]}],
            "queries[0].attributes: '-x' is not a valid Git attribute name",
        ),
        (
            [
                {"id": "q", "repository": "/w", "paths": ["a"], "attributes": ["m"]},
                {"id": "q", "repository": "/w", "paths": ["b"], "attributes": ["m"]},
            ],
            "queries: duplicate query id 'q'",
        ),
        (
            [
                {
                    "id": "q",
                    "repository": "relative",
                    "paths": ["a"],
                    "attributes": ["m"],
                }
            ],
            "queries[0].repository: 'relative' must be an absolute path",
        ),
    ],
)
def test_validate_queries_rejects_malformed_requests(
    queries: object, message: str
) -> None:
    """Every malformed shape fails with a message naming the offending field."""
    with pytest.raises(GitAttributeError, match=_escaped(message)):
        validate_queries(queries)


def _escaped(message: str) -> str:
    """Return *message* as a regular expression that matches it literally."""
    return re.escape(message)


@pytest.mark.parametrize(
    ("paths", "message"),
    [
        (["/etc/passwd"], "queries[0].paths: '/etc/passwd' must be relative"),
        (["a", "a"], "queries[0].paths: duplicate path 'a'"),
        (["a\0b"], "queries[0].paths[0]: must not contain a NUL byte"),
    ],
)
def test_validate_queries_rejects_invalid_path_vectors(
    paths: list[str], message: str
) -> None:
    """Absolute, repeated and NUL-bearing paths cannot be requested."""
    queries = [{"id": "q", "repository": "/w", "paths": paths, "attributes": ["merge"]}]

    with pytest.raises(GitAttributeError, match=_escaped(message)):
        validate_queries(queries)


def test_validate_queries_rejects_repeated_attributes() -> None:
    """A repeated attribute in one query would make one result ambiguous."""
    queries = [
        {"id": "q", "repository": "/w", "paths": ["a"], "attributes": ["m", "m"]}
    ]

    with pytest.raises(
        GitAttributeError,
        match=_escaped("queries[0].attributes: duplicate attribute 'm'"),
    ):
        validate_queries(queries)


def test_coalesce_queries_groups_compatible_requests_in_caller_order() -> None:
    """One group is built per repository and attribute vector."""
    groups = coalesce_queries([
        _request("first", "/a"),
        _request("second", "/a", attributes=("diff",)),
        _request("third", "/b"),
        _request("fourth", "/a", paths=("c.rs",)),
    ])

    assert [group.query_ids for group in groups] == [
        ("first", "fourth"),
        ("second",),
        ("third",),
    ], "requests sharing a repository and attribute vector must share a group"
    assert groups[0].repository == "/a", "groups must keep their repository"
    assert groups[0].attributes == ("merge",), "groups must keep their attribute vector"


def test_coalesce_queries_keeps_each_slot_and_deduplicates_paths() -> None:
    """Slots preserve caller order while the Git query lists each path once."""
    (group,) = coalesce_queries([
        _request("one", paths=("b.rs", "a.rs")),
        _request("two", paths=("c.rs",)),
    ])

    assert group.slots == (
        ("one", "b.rs"),
        ("one", "a.rs"),
        ("two", "c.rs"),
    ), "every requested identity must retain its own slot"
    assert group.paths == ("b.rs", "a.rs", "c.rs"), (
        "the Git query must list paths in first-appearance order"
    )


def test_coalesce_queries_allows_a_path_under_different_attributes() -> None:
    """Different attribute vectors cannot make one path ambiguous."""
    groups = coalesce_queries([
        _request("merge", attributes=("merge",)),
        _request("diff", attributes=("diff",)),
    ])

    assert [group.paths for group in groups] == [("a.rs",), ("a.rs",)], (
        "distinct attribute vectors must stay in distinct groups"
    )


def test_coalesce_queries_rejects_a_path_shared_within_a_group() -> None:
    """Two queries asking the same path in one group would collide."""
    queries = validate_queries([
        {
            "id": "first",
            "repository": "/w",
            "paths": ["a.rs"],
            "attributes": ["merge"],
        },
        {
            "id": "second",
            "repository": "/w",
            "paths": ["a.rs"],
            "attributes": ["merge"],
        },
    ])

    with pytest.raises(GitAttributeError) as caught:
        coalesce_queries(queries)

    assert str(caught.value) == DUPLICATE_PATH_MESSAGE, (
        "the failure must name both queries, the repository, the shared path "
        "and the attribute vector"
    )
