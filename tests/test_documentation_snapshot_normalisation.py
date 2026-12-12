"""Snapshot normalisation contracts for documentation comparisons.

Documentation snapshots are compared as logical Markdown records rather than
physical lines, so a formatter that re-wraps a paragraph or list item does not
fail the contract while a change in documentation meaning still does. These
tests pin that boundary from both sides: equivalent wrappings must compare
equal, and genuine differences -- reworded anchors, merged list items, or
authored Markdown hard breaks -- must not.

The normalisation itself lives in `documentation_snapshot_normalisation`.

Run with `pytest -q tests/test_documentation_snapshot_normalisation.py`. A
failure means snapshot comparison has become sensitive to formatting, or
blind to a real documentation change.
"""

import re
from pathlib import Path

import pytest
from documentation_snapshot_normalisation import _normalise_snapshot
from documentation_snapshots import SnapshotComparison
from hypothesis import given
from hypothesis import strategies as st


def test_snapshot_comparison_ignores_wrapped_list_continuations() -> None:
    """Verify format-only list wrapping does not invalidate snapshots."""
    comparison = SnapshotComparison(
        name="example.md",
        path=Path("example.md"),
        actual="- one list item split across\n  two lines\n",
        expected="- one list item\n  split across two lines\n",
    )

    assert comparison.matched, "equivalent wrapped snapshots should match"


# A continuation line is folded into the item above it only when it does not
# itself open a new logical record. A word drawn as the first token of that
# line would otherwise turn it into a bullet, an ordered-list item, or a
# heading, so the wrapped and unwrapped forms would legitimately differ.
_RECORD_OPENING_TOKEN = re.compile(r"^(?:[-*+]|\d+\.|#{1,6})$")


SNAPSHOT_WORDS = st.lists(
    st.text(
        alphabet=st.characters(
            blacklist_categories=("Cs", "Cc", "Zs", "Zl", "Zp"),
            blacklist_characters="\n\r",
        ),
        min_size=1,
        max_size=20,
    ).filter(lambda word: not _RECORD_OPENING_TOKEN.match(word)),
    min_size=2,
    max_size=8,
)


@given(words=SNAPSHOT_WORDS)
def test_snapshot_normalisation_preserves_wrapped_list_content(
    words: list[str],
) -> None:
    """Formatter-style wrapping preserves generated list-item content."""
    split_at = len(words) // 2
    wrapped = f"- {' '.join(words[:split_at])}\n  {' '.join(words[split_at:])}\n"
    unwrapped = f"- {' '.join(words)}\n"
    canonical = unwrapped

    assert _normalise_snapshot(wrapped) == canonical, (
        "wrapped list-item content should be preserved"
    )
    assert _normalise_snapshot(unwrapped) == canonical, (
        "unwrapped list-item content should be preserved"
    )


def test_wrapped_continuation_beginning_with_a_hash_stays_content() -> None:
    """A wrapped item whose continuation starts with ``#`` is not a heading."""
    wrapped = "- 0\n  # 0\n"
    unwrapped = "- 0 # 0\n"

    assert _normalise_snapshot(wrapped) == unwrapped, (
        "an indented continuation that begins with '#' must stay in its item"
    )
    assert _snapshot_comparison_of(wrapped, unwrapped).matched, (
        "a wrap point before '#' must not change normalised snapshot content"
    )


def test_heading_at_the_beginning_of_a_line_still_opens_a_record() -> None:
    """The heading that does start the line remains a record boundary."""
    assert _normalise_snapshot("- item\n# Heading\n").splitlines() == [
        "- item",
        "# Heading",
    ], "a heading at the beginning of the line must open its own record"


def test_snapshot_normalisation_handles_long_wrapped_list_item() -> None:
    """A long wrapped item is joined once without losing fragment content."""
    fragments = [f"fragment-{index}" for index in range(1_000)]
    wrapped = "- parent\n" + "".join(f"  {fragment}\n" for fragment in fragments)
    canonical = f"- parent {' '.join(fragments)}\n"

    assert _normalise_snapshot(wrapped) == canonical, (
        "long wrapped list-item content should be preserved"
    )


@pytest.mark.parametrize("nested_marker", ["-", "+", "*", "1."])
def test_snapshot_comparison_preserves_nested_list_items(nested_marker: str) -> None:
    """Verify nested list items remain distinct from prose continuations."""
    comparison = SnapshotComparison(
        name="example.md",
        path=Path("example.md"),
        actual=f"- parent item\n  {nested_marker} nested item\n",
        expected=f"- parent item {nested_marker} nested item\n",
    )

    assert not comparison.matched, "nested list items should remain separate"


GENERATOR_WRAPPED_SNAPSHOT = (
    "# Developers' Guide: Role Variable Contracts\n"
    "\n"
    "## Documentation Anchors\n"
    "\n"
    "Role variables carry a public contract that extracted roles must keep\n"
    "stable across the collection boundary.\n"
    "\n"
    "- defaults source: Use `defaults/main.yml` for non-secret, low-precedence\n"
    "  public defaults for configurable package lists and agent clients.\n"
    "- vars internal only: `vars/main.yml` is internal. It is not a public\n"
    "  interface for role consumers.\n"
)

FORMATTER_WRAPPED_SNAPSHOT = (
    "# Developers' Guide: Role Variable Contracts\n"
    "\n"
    "## Documentation Anchors\n"
    "\n"
    "Role variables carry a public contract that extracted\n"
    "roles must keep stable across the collection boundary.\n"
    "\n"
    "- defaults source: Use `defaults/main.yml` for non-secret,\n"
    "    low-precedence public defaults for configurable package\n"
    "    lists and agent clients.\n"
    "- vars internal only: `vars/main.yml` is internal. It is not\n"
    "    a public interface for role consumers.\n"
)


def _snapshot_comparison_of(actual: str, expected: str) -> SnapshotComparison:
    """Return a snapshot comparison for two in-memory snapshot bodies."""
    return SnapshotComparison(
        name="example.md",
        path=Path("example.md"),
        actual=actual,
        expected=expected,
    )


class TestSnapshotWrappingNormalisation:
    """Exercise wrap-insensitive documentation snapshot comparison."""

    def test_snapshot_normalisation_ignores_generator_and_formatter_wrapping(
        self,
    ) -> None:
        """Differently wrapped renderings of one snapshot normalise identically."""
        assert GENERATOR_WRAPPED_SNAPSHOT != FORMATTER_WRAPPED_SNAPSHOT, (
            "the fixtures must differ physically for this test to mean anything"
        )

        assert _normalise_snapshot(GENERATOR_WRAPPED_SNAPSHOT) == _normalise_snapshot(
            FORMATTER_WRAPPED_SNAPSHOT
        ), "continuation-line wrapping must not change normalised snapshot content"

    @pytest.mark.parametrize(
        ("actual", "expected"),
        [
            (GENERATOR_WRAPPED_SNAPSHOT, FORMATTER_WRAPPED_SNAPSHOT),
            (FORMATTER_WRAPPED_SNAPSHOT, GENERATOR_WRAPPED_SNAPSHOT),
            (GENERATOR_WRAPPED_SNAPSHOT, GENERATOR_WRAPPED_SNAPSHOT),
            (FORMATTER_WRAPPED_SNAPSHOT, FORMATTER_WRAPPED_SNAPSHOT),
        ],
    )
    def test_snapshot_comparison_is_symmetric_across_wrapping(
        self,
        actual: str,
        expected: str,
    ) -> None:
        """Either side of the comparison may carry either wrapping style."""
        assert _snapshot_comparison_of(actual, expected).matched, (
            "snapshot comparison must not depend on which side was rewrapped"
        )

    def test_snapshot_normalisation_preserves_heading_boundaries(self) -> None:
        """Headings stay standalone records rather than folding into prose."""
        records = _normalise_snapshot(GENERATOR_WRAPPED_SNAPSHOT).splitlines()

        assert records[:3] == [
            "# Developers' Guide: Role Variable Contracts",
            "",
            "## Documentation Anchors",
        ], "each heading must stay its own record, keeping the blank line between"
        assert records[4].startswith("Role variables carry a public contract"), (
            "prose after a heading must open a new record, not extend the heading"
        )
        assert records[4].endswith("across the collection boundary."), (
            "wrapped prose lines must be joined into one logical record"
        )

    def test_snapshot_normalisation_keeps_adjacent_list_items_separate(self) -> None:
        """Adjacent anchors stay distinct records after continuation joining."""
        records = _normalise_snapshot(GENERATOR_WRAPPED_SNAPSHOT).splitlines()
        anchor_records = [record for record in records if record.startswith("- ")]

        assert len(anchor_records) == 2, "each anchor must remain a separate record"
        assert anchor_records[0].startswith("- defaults source: "), (
            "the first anchor must keep its label and joined prose"
        )
        assert anchor_records[1].startswith("- vars internal only: "), (
            "the second anchor must not be folded into the first"
        )

    def test_snapshot_normalisation_detects_changed_anchor_word(self) -> None:
        """A reworded anchor is still a mismatch once wrapping is normalised."""
        reworded = FORMATTER_WRAPPED_SNAPSHOT.replace(
            "is internal", "is a public interface"
        )

        assert not _snapshot_comparison_of(
            reworded, GENERATOR_WRAPPED_SNAPSHOT
        ).matched, "normalisation must not hide documentation content changes"


class TestSnapshotHardBreakNormalisation:
    """Exercise Markdown hard breaks against incidental wrapping."""

    HARD_BROKEN = "alpha beta  \ngamma delta\n"
    SOFT_WRAPPED = "alpha beta\ngamma delta\n"

    def test_hard_break_stays_distinct_from_ordinary_wrapping(self) -> None:
        """Two trailing spaces are an authored break, not a wrap point."""
        assert _normalise_snapshot(self.SOFT_WRAPPED) == "alpha beta gamma delta\n", (
            "a soft wrap must join into one logical record"
        )
        assert _normalise_snapshot(self.HARD_BROKEN) == "alpha beta\ngamma delta\n", (
            "a hard break must close the record instead of joining"
        )
        assert not _snapshot_comparison_of(
            self.HARD_BROKEN, self.SOFT_WRAPPED
        ).matched, "a hard break must not compare equal to ordinary wrapping"

    def test_hard_break_survives_inside_a_list_item(self) -> None:
        """A hard break splits a list item without merging the next line in."""
        records = _normalise_snapshot(
            "- anchor: first clause  \n  second clause\n"
        ).splitlines()

        assert records == ["- anchor: first clause", "second clause"], (
            "the hard break must end the list-item record"
        )

    def test_trailing_single_space_remains_ordinary_wrapping(self) -> None:
        """One trailing space is insignificant whitespace, not a hard break."""
        assert _normalise_snapshot("alpha beta \ngamma\n") == "alpha beta gamma\n", (
            "a single trailing space must not be read as a hard break"
        )
