"""Property tests for the pure text rewrite of the Rocky repository module.

``apply_substitutions`` is pure, so its invariants hold for any text rather than
for the sampled repository files in ``test_molecule_rocky_repo_rewrite``.
"""

from __future__ import annotations

import re

from ansible_collections.df12.agent_configs.plugins.modules import (
    molecule_rocky_repo_rewrite as rewrite,
)
from hypothesis import given
from hypothesis import strategies as st

_LINE = st.one_of(
    st.just("mirrorlist=https://example.invalid/list"),
    st.just("#baseurl=https://example.invalid/os/"),
    st.just("baseurl=https://example.invalid/os/"),
    st.just("#mirrorlist=https://example.invalid/list"),
    st.from_regex(r"[a-z]{1,8}=[a-z0-9]{0,8}", fullmatch=True),
)
_TEXT = st.lists(_LINE, max_size=12).map("\n".join)
_COMPILED = [
    (re.compile(r"^mirrorlist=", re.MULTILINE), "#mirrorlist="),
    (re.compile(r"^#baseurl=", re.MULTILINE), "baseurl="),
]


@given(_TEXT)
def test_rewriting_twice_changes_nothing_more(text: str) -> None:
    """Once rewritten, the same substitutions find nothing further to change."""
    once, _ = rewrite.apply_substitutions(text, _COMPILED)

    twice, counts = rewrite.apply_substitutions(once, _COMPILED)

    assert twice == once, "a second pass must not alter the text"
    assert counts == [0, 0], "a second pass must report no matches"


@given(_TEXT)
def test_counts_equal_the_matches_in_the_input(text: str) -> None:
    """Report exactly the number of lines each expression matched."""
    _, counts = rewrite.apply_substitutions(text, _COMPILED)

    lines = text.split("\n")
    mirrorlists = sum(line.startswith("mirrorlist=") for line in lines)
    baseurls = sum(line.startswith("#baseurl=") for line in lines)
    assert counts[0] == mirrorlists, "the mirrorlist count must match the input"
    assert counts[1] == baseurls, "the baseurl count must match the input"


@given(_TEXT)
def test_lines_that_do_not_match_are_preserved_in_order(text: str) -> None:
    """Leave every unmatched line, and the line count, exactly as it was."""
    rewritten, _ = rewrite.apply_substitutions(text, _COMPILED)

    before = text.split("\n")
    after = rewritten.split("\n")
    assert len(after) == len(before), "substitution must not add or drop lines"
    for old, new in zip(before, after, strict=True):
        if not old.startswith(("mirrorlist=", "#baseurl=")):
            assert new == old, "an unmatched line must be unchanged"
