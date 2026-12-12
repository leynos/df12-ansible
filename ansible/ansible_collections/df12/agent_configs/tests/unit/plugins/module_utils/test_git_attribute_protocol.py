"""Tests for the ``git check-attr -z`` argument vector and protocol parser."""

from __future__ import annotations

import re

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.git_attribute_protocol import (
    AttributeObservation,
    build_argv,
    group_observations,
    interpret_value,
    parse_check_attr,
    stdin_payload,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.git_attributes import (
    AttributeGroup,
    GitAttributeError,
)

# The argument vector is the contract this test pins: a shell-free list naming
# the attributes only, with the paths carried on standard input. Naming the
# whole vector keeps that split readable, where a snapshot would hide it behind
# a fixture file.
EXPECTED_ARGV = (
    "/usr/bin/git",
    "-C",
    "/work",
    "check-attr",
    "--stdin",
    "-z",
    "merge",
    "diff",
)

# Path-major, attribute-minor resolution is the other contract: every requested
# pair keeps its own state and value rather than sharing a record.
PATH_MAJOR_RECORDS = {
    ("a.rs", "merge"): ("value", "weave"),
    ("a.rs", "diff"): ("unset", "unset"),
    ("b.rs", "merge"): ("unspecified", "unspecified"),
    ("b.rs", "diff"): ("set", "set"),
}

# ``as_result`` is the record an operator sees, so its complete shape is pinned
# as one mapping instead of one assertion per field.
SECOND_OBSERVATION_RESULT = {
    "query": "second",
    "repository": "/work",
    "path": "b.rs",
    "attribute": "merge",
    "state": "unspecified",
    "value": "unspecified",
}


def _group(
    *,
    paths: tuple[str, ...] = ("a.rs",),
    attributes: tuple[str, ...] = ("merge",),
    repository: str = "/work",
) -> AttributeGroup:
    """Return a one-query group over *paths* and *attributes*."""
    return AttributeGroup(
        repository=repository,
        attributes=attributes,
        slots=tuple(("q", path) for path in paths),
    )


def _records(rows: list[tuple[str, str, str]]) -> bytes:
    """Encode protocol rows as Git's NUL-delimited output."""
    return b"".join(
        path.encode() + b"\0" + attribute.encode() + b"\0" + value.encode() + b"\0"
        for path, attribute, value in rows
    )


def test_build_argv_leaves_paths_for_standard_input() -> None:
    """The vector names no path, so a batch cannot outgrow the argument limit."""
    group = _group(paths=("-leading.rs", "b.rs"), attributes=("merge", "diff"))

    argv = build_argv("/usr/bin/git", group)

    assert argv == EXPECTED_ARGV, (
        "the vector must be built without a shell and keep attribute order"
    )


def test_stdin_payload_carries_every_path_nul_terminated() -> None:
    """A leading dash, a space and a newline all survive as path bytes."""
    group = _group(paths=("-leading.rs", "has space.rs", "line\nbreak.rs"))

    assert stdin_payload(group) == b"-leading.rs\0has space.rs\0line\nbreak.rs\0", (
        "each path must reach Git exactly as the caller wrote it"
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("set", ("set", "set")),
        ("unset", ("unset", "unset")),
        ("unspecified", ("unspecified", "unspecified")),
        ("weave", ("value", "weave")),
        ("", ("value", "")),
    ],
)
def test_interpret_value_distinguishes_named_states_from_values(
    raw: str, expected: tuple[str, str]
) -> None:
    """Git's three named states are reported as states, everything else as a value."""
    assert interpret_value(raw) == expected, (
        f"{raw!r} must produce the documented state and raw value"
    )


def test_parse_check_attr_reads_path_major_attribute_minor_records() -> None:
    """Results follow the requested path order, then the attribute order."""
    group = _group(paths=("a.rs", "b.rs"), attributes=("merge", "diff"))
    stdout = _records([
        ("a.rs", "merge", "weave"),
        ("a.rs", "diff", "unset"),
        ("b.rs", "merge", "unspecified"),
        ("b.rs", "diff", "set"),
    ])

    resolved = parse_check_attr(stdout, group=group)

    assert resolved == PATH_MAJOR_RECORDS, (
        "each requested pair must resolve to its own record"
    )


def test_parse_check_attr_preserves_an_empty_value_and_unusual_paths() -> None:
    """An empty value and whitespace-bearing paths survive the protocol round trip."""
    group = _group(paths=("has space.rs", "line\nbreak.rs", "empty.rs"))

    resolved = parse_check_attr(
        _records([
            ("has space.rs", "merge", "weave"),
            ("line\nbreak.rs", "merge", "text"),
            ("empty.rs", "merge", ""),
        ]),
        group=group,
    )

    assert resolved["empty.rs", "merge"] == ("value", ""), (
        "an explicitly empty value must not collapse to unspecified"
    )
    assert resolved["has space.rs", "merge"] == ("value", "weave"), (
        "a path containing a space must be correlated exactly"
    )
    assert resolved["line\nbreak.rs", "merge"] == ("value", "text"), (
        "a path containing a newline must be correlated exactly"
    )


@pytest.mark.parametrize(
    ("stdout", "message"),
    [
        ("not-bytes", "expected bytes from git check-attr"),
        (b"a.rs\0merge\0weave", "is not NUL-terminated"),
        (b"a.rs\0merge\0weave\0", "expected 2 records"),
        (
            b"a.rs\0merge\0weave\0b.rs\0merge\0text\0c.rs\0merge\0set\0",
            "expected 2 records",
        ),
    ],
)
def test_parse_check_attr_rejects_unusable_output(stdout: object, message: str) -> None:
    """Missing terminators and wrong record counts fail instead of dropping data."""
    group = _group(paths=("a.rs", "b.rs"))

    with pytest.raises(GitAttributeError, match=re.escape(message)):
        parse_check_attr(stdout, group=group)


def test_parse_check_attr_rejects_a_reordered_path() -> None:
    """A record for the wrong path cannot be attributed to the request."""
    group = _group(paths=("a.rs", "b.rs"))
    stdout = _records([("b.rs", "merge", "weave"), ("a.rs", "merge", "text")])

    with pytest.raises(
        GitAttributeError,
        match=re.escape("expected path 'a.rs' but git check-attr echoed 'b.rs'"),
    ):
        parse_check_attr(stdout, group=group)


def test_parse_check_attr_rejects_a_swapped_attribute() -> None:
    """Attribute order is part of the protocol and cannot be reordered silently."""
    group = _group(attributes=("merge", "diff"))
    stdout = _records([("a.rs", "diff", "weave"), ("a.rs", "merge", "text")])

    with pytest.raises(GitAttributeError, match="echoed a different attribute"):
        parse_check_attr(stdout, group=group)


def test_parse_check_attr_rejects_an_undecodable_value() -> None:
    """Non-UTF-8 bytes are reported as malformed rather than replacement-decoded."""
    group = _group()

    with pytest.raises(
        GitAttributeError,
        match=re.escape("undecodable value for 'a.rs' attribute 'merge'"),
    ):
        parse_check_attr(b"a.rs\0merge\0\xff\0", group=group)


def test_group_observations_correlates_each_slot_with_its_query() -> None:
    """Observations keep request identity, slot order and attribute order."""
    group = AttributeGroup(
        repository="/work",
        attributes=("merge", "diff"),
        slots=(("first", "a.rs"), ("second", "b.rs")),
    )
    resolved = {
        ("a.rs", "merge"): ("value", "weave"),
        ("a.rs", "diff"): ("unset", "unset"),
        ("b.rs", "merge"): ("unspecified", "unspecified"),
        ("b.rs", "diff"): ("set", "set"),
    }

    observations = group_observations(group, resolved)

    assert [observation.query_id for observation in observations] == [
        "first",
        "first",
        "second",
        "second",
    ], "observations must be slot-major in caller order"
    assert observations[2].as_result() == SECOND_OBSERVATION_RESULT, (
        "as_result must expose every documented field for one observation"
    )
    assert isinstance(observations[0], AttributeObservation), (
        "group_observations must return typed observations"
    )
