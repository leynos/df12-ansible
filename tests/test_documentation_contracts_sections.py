"""Focused section and snapshot contracts for project documentation."""

import re

import pytest
from documentation_contract_patterns import (
    ADR_002_NORMATIVE_PATTERNS,
    ADR_002_PATTERNS,
    DEVELOPERS_GUIDE_PATTERNS,
    ROLE_VARIABLE_CONTRACT_PATTERNS,
    ROLE_VARIABLE_CONTRACT_SNAPSHOT_ANCHORS,
)
from documentation_projection import (
    ADR_002_SNAPSHOT,
    COLLECTION_BOUNDARY_SNAPSHOT,
    ROLE_VARIABLE_CONTRACTS_SNAPSHOT,
    PatternCheck,
    missing_heading_message,
    missing_pattern_messages,
    pattern_checks,
    redacted_anchor_snapshot,
    render_snapshots,
    section_after_heading,
    section_pattern_checks,
    sections_pattern_checks,
)
from documentation_snapshots import (
    DocumentationPaths,
    DocumentationTexts,
    SnapshotComparison,
    SnapshotDocument,
    check_snapshots,
    snapshot_comparison,
)


def _assert_patterns_and_snapshot_match(
    missing_patterns: tuple[str, ...],
    comparison: SnapshotComparison,
) -> None:
    """Assert no patterns were missing and the snapshot comparison matched.

    Parameters
    ----------
    missing_patterns : tuple[str, ...]
        Diagnostics from ``missing_pattern_messages``; must be empty.
    comparison : SnapshotComparison
        Result of ``snapshot_comparison``; must report a match.
    """
    assert not missing_patterns, "\n".join(missing_patterns)
    assert comparison.matched, comparison.message


class TestSectionAfterHeading:
    """Exercise the section after heading contract."""

    def test_section_after_heading_returns_expected_body(self) -> None:
        """Verify heading extraction stops at the next level-two heading."""
        content = "intro\n## First\nkept\n### Child\nalso kept\n## Second\nignored\n"

        section = section_after_heading(content, "## First")
        expected_section = "\nkept\n### Child\nalso kept"

        assert section == expected_section, (
            "extraction must keep deeper headings and stop at the next level two"
        )

    def test_section_after_heading_reports_missing_heading(self) -> None:
        """Verify missing headings produce a clear domain error."""
        expected_message = missing_heading_message("## Missing")

        with pytest.raises(ValueError, match=f"^{re.escape(expected_message)}$"):
            section_after_heading("## Present\nbody\n", "## Missing")

    @pytest.mark.parametrize(
        ("content", "heading", "expected"),
        [
            (
                "\n".join((
                    "# Title",
                    "",
                    "Introductory text.",
                    "",
                    "## Last section",
                    "Last body line 1",
                    "Last body line 2",
                )),
                "## Last section",
                "\nLast body line 1\nLast body line 2",
            ),
            (
                "\n".join((
                    "# Title",
                    "",
                    "Preamble.",
                    "",
                    "## Target section",
                    "First body line",
                    "",
                    "## Other section",
                    "Other body line",
                    "",
                    "## Target section",
                    "Second body line",
                )),
                "## Target section",
                "\nFirst body line\n",
            ),
            (
                "\n".join((
                    "# Title",
                    "",
                    "Prose mentions ## Decision before the heading.",
                    "",
                    "### Decision details",
                    "Deeper heading body",
                    "",
                    "## Decision",
                    "Decision body",
                    "",
                    "## Consequences",
                    "Ignored body",
                )),
                "## Decision",
                "\nDecision body\n",
            ),
        ],
    )
    def test_section_after_heading_edge_cases(
        self,
        content: str,
        heading: str,
        expected: str,
    ) -> None:
        """Verify heading extraction at document boundaries and duplicates."""
        assert section_after_heading(content, heading) == expected, (
            f"extraction of {heading!r} must ignore prose mentions and duplicates"
        )


class TestRedactedAnchorSnapshot:
    """Exercise the redacted anchor projection."""

    def test_anchor_records_each_check_result(self) -> None:
        """An unmatched check renders ``missing``, not ``present``.

        The projection exists to register that a documented contract stopped
        holding. Recording ``present`` unconditionally would make the snapshot
        assert its own success and never detect a lost anchor.
        """
        rendered = redacted_anchor_snapshot(
            "Example",
            (
                PatternCheck(label="kept", pattern=r"kept", matched=True),
                PatternCheck(label="lost", pattern=r"lost", matched=False),
            ),
        )

        assert "- kept: present" in rendered, "a matched check must record present"
        assert "- lost: missing" in rendered, "an unmatched check must record missing"
        assert "- lost: present" not in rendered, (
            "an unmatched check must not be reported as present"
        )


class TestDevelopersGuideContracts:
    """Exercise the developers' guide contracts."""

    def test_developers_guide_documents_extracted_role_switch_rule(
        self,
        documentation_texts: DocumentationTexts,
        snapshots: dict[str, SnapshotDocument],
    ) -> None:
        """Verify the developers' guide records the full extracted-role rule."""
        checks = section_pattern_checks(
            documentation_texts.developers_guide,
            "Collection Boundary",
            DEVELOPERS_GUIDE_PATTERNS,
        )
        missing_patterns = missing_pattern_messages(checks)
        comparison = snapshot_comparison(
            snapshots[COLLECTION_BOUNDARY_SNAPSHOT],
            render_snapshots()[COLLECTION_BOUNDARY_SNAPSHOT],
        )

        _assert_patterns_and_snapshot_match(missing_patterns, comparison)

    def test_developers_guide_documents_role_variable_contract_convention(
        self,
        documentation_texts: DocumentationTexts,
        snapshots: dict[str, SnapshotDocument],
    ) -> None:
        """Verify the developers' guide records extracted-role variable contracts."""
        section = section_after_heading(
            documentation_texts.developers_guide,
            "## Role Variable Contracts",
        )
        checks = section_pattern_checks(
            documentation_texts.developers_guide,
            "Role Variable Contracts",
            ROLE_VARIABLE_CONTRACT_PATTERNS,
        )
        missing_patterns = missing_pattern_messages(checks)
        comparison = snapshot_comparison(
            snapshots[ROLE_VARIABLE_CONTRACTS_SNAPSHOT],
            render_snapshots()[ROLE_VARIABLE_CONTRACTS_SNAPSHOT],
        )

        _assert_patterns_and_snapshot_match(missing_patterns, comparison)
        normalised_section = section.casefold()
        for _label, _description, snippet in ROLE_VARIABLE_CONTRACT_SNAPSHOT_ANCHORS:
            assert snippet.casefold() in normalised_section, (
                f"anchor snippet {snippet!r} must appear in the section"
            )


class TestArchitectureDecisionRecord002:
    """Exercise the ADR-002 contract."""

    def test_adr_002_collection_boundary_exists_and_records_decision(
        self,
        documentation_paths: DocumentationPaths,
        documentation_texts: DocumentationTexts,
        snapshots: dict[str, SnapshotDocument],
    ) -> None:
        """Verify ADR-002 exists and records the compatibility decision."""
        assert documentation_paths.adr_002.is_file(), (
            f"{documentation_paths.adr_002} must exist as the normative decision record"
        )

        checks = sections_pattern_checks(
            documentation_texts.adr_002,
            ("Decision", "Consequences"),
            ADR_002_PATTERNS,
        )
        missing_patterns = missing_pattern_messages(checks)
        comparison = snapshot_comparison(
            snapshots[ADR_002_SNAPSHOT],
            render_snapshots()[ADR_002_SNAPSHOT],
        )

        _assert_patterns_and_snapshot_match(missing_patterns, comparison)

    def test_adr_002_records_normative_boundary_paragraphs(
        self,
        documentation_paths: DocumentationPaths,
        documentation_texts: DocumentationTexts,
    ) -> None:
        """Verify ADR-002 keeps the normative collection-boundary decisions."""
        assert documentation_paths.adr_002.is_file(), (
            f"{documentation_paths.adr_002} must exist as the normative decision record"
        )

        checks = pattern_checks(
            documentation_texts.adr_002,
            ADR_002_NORMATIVE_PATTERNS,
        )
        missing_patterns = missing_pattern_messages(checks)

        assert not missing_patterns, "\n".join(missing_patterns)


def test_committed_documentation_snapshots_are_current() -> None:
    """Every registered snapshot must match its generated projection."""
    diffs = check_snapshots()

    assert not diffs, (
        "documentation snapshots are stale; run `make docs-snapshots` if the "
        "documentation change is intentional:\n" + "\n".join(diffs)
    )
