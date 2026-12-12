"""Unit tests for the shared key-path helper.

``split_key_path`` is the reason this utility exists (issue #174): the two
structured-config modules carried byte-identical copies of the scanner, and
nothing enforced the sync. These tests address the scanner directly, so the
contract it was extracted for — escaped dots, a trailing backslash, and empty
components — is stated once rather than inferred from whichever module happens
to exercise it.
"""

from __future__ import annotations

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    key_paths,
)
from hypothesis import given
from hypothesis import strategies as st

# A path component with no separator and no escape character: the alphabet a
# caller can use without any of the scanner's special handling being involved.
_PLAIN_CHARACTER = st.characters(exclude_characters="\\.")
_PLAIN_COMPONENT = st.text(_PLAIN_CHARACTER, min_size=1)
_PLAIN_PATH = st.lists(_PLAIN_COMPONENT, min_size=1).map(".".join)


def test_split_key_path_returns_components_in_traversal_order() -> None:
    """A plain dotted path splits into its components, in order."""
    assert key_paths.split_key_path("env.CARGO_HOME.bin") == [
        "env",
        "CARGO_HOME",
        "bin",
    ], "plain dotted paths should split in traversal order"


def test_split_key_path_keeps_an_escaped_dot_in_its_component() -> None:
    """An escaped dot is data, not a separator."""
    assert key_paths.split_key_path(r"env.a\.b.c") == ["env", "a.b", "c"], (
        "an escaped dot should remain inside its component"
    )


def test_split_key_path_keeps_a_trailing_backslash_as_a_literal() -> None:
    """A trailing backslash escapes nothing and is not silently dropped."""
    assert key_paths.split_key_path("env.trailing\\") == ["env", "trailing\\"], (
        "a trailing backslash should be preserved literally"
    )


def test_split_key_path_accepts_a_single_component() -> None:
    """A key with no separator is a one-component path."""
    assert key_paths.split_key_path("RUSTC_WRAPPER") == ["RUSTC_WRAPPER"], (
        "a key without separators should remain a single component"
    )


@pytest.mark.parametrize(
    "key",
    [
        pytest.param("", id="empty-key"),
        pytest.param("a..b", id="empty-middle-component"),
        pytest.param(".a", id="leading-dot"),
        pytest.param("a.", id="trailing-dot"),
    ],
)
def test_split_key_path_rejects_empty_components(key: str) -> None:
    """A path with any empty component is refused rather than silently traversed."""
    with pytest.raises(ValueError, match="empty path components"):
        key_paths.split_key_path(key)


@given(_PLAIN_PATH)
def test_split_key_path_round_trips_a_plain_path(path: str) -> None:
    """Joining the components of a separator-free path recovers the key."""
    assert ".".join(key_paths.split_key_path(path)) == path, (
        "splitting then joining must be the identity on plain paths"
    )


@given(_PLAIN_COMPONENT, _PLAIN_COMPONENT)
def test_split_key_path_escaped_separator_is_literal(left: str, right: str) -> None:
    """Escaping the separator keeps the two components distinct."""
    joined = f"{left}\\.{right}"
    assert key_paths.split_key_path(joined) == [f"{left}.{right}"], (
        "an escaped separator must stay inside its component"
    )
