"""Generate and verify the documentation-contract snapshot projections.

The documentation contracts compare a projection of the live Markdown sources
against committed snapshots under ``tests/__snapshots__``. Two projections
exist. A *redacted anchor* projection records only which contract patterns
matched, so structural drift is caught without freezing prose. A
*documentation anchor* projection copies the line containing each anchor
snippet verbatim, so the snapshot is an independent oracle that fails when the
documented rule itself changes.

Both the pytest suite and the maintenance CLI render snapshots through
:func:`render_snapshots`, so a regeneration cannot disagree with the gate that
checks it. This module only renders; :mod:`documentation_snapshots` compares
the result with the committed files and provides the ``--check``/``--write``
command line behind ``make docs-snapshots``.
"""

from __future__ import annotations

import re
import textwrap
import typing as typ
from pathlib import Path

from documentation_contract_patterns import (
    ADR_002_PATTERNS,
    DEVELOPERS_GUIDE_PATTERNS,
    ROLE_VARIABLE_CONTRACT_SNAPSHOT_ANCHORS,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVELOPERS_GUIDE = REPO_ROOT / "docs/developers-guide.md"
ADR_002 = REPO_ROOT / "docs/adrs/adr-0002-collection-boundary.md"

COLLECTION_BOUNDARY_SNAPSHOT = "developers_guide_collection_boundary.md"
ROLE_VARIABLE_CONTRACTS_SNAPSHOT = "developers_guide_role_variable_contracts.md"
ADR_002_SNAPSHOT = "adr_002_collection_boundary.md"

SNAPSHOT_NAMES: tuple[str, ...] = (
    COLLECTION_BOUNDARY_SNAPSHOT,
    ROLE_VARIABLE_CONTRACTS_SNAPSHOT,
    ADR_002_SNAPSHOT,
)


class PatternCheck(typ.NamedTuple):
    """Result of checking one documentation contract pattern."""

    label: str
    pattern: str
    matched: bool


def missing_heading_message(heading: str) -> str:
    """Return the diagnostic for a missing required heading.

    Parameters
    ----------
    heading
        The heading that was expected.

    Returns
    -------
    str
        A message naming the absent heading.
    """
    return f"heading {heading!r} not found in content"


def section_after_heading(content: str, heading: str) -> str:
    """Return the body of a level-two Markdown section.

    Parameters
    ----------
    content
        Markdown content to search.
    heading
        Heading line that must be present in ``content``.

    Returns
    -------
    str
        Text between ``heading`` and the next level-two heading.

    Raises
    ------
    ValueError
        Raised when ``heading`` is not present in ``content``.
    """
    heading_line = re.compile(rf"(?m)^{re.escape(heading)}[ \t]*$")
    match = heading_line.search(content)
    if match is None:
        raise ValueError(missing_heading_message(heading))
    rest = content[match.end() :]
    next_heading = rest.find("\n## ")
    if next_heading == -1:
        return rest
    return rest[:next_heading]


def pattern_checks(
    text: str,
    patterns: tuple[tuple[str, str], ...],
) -> tuple[PatternCheck, ...]:
    """Return contract pattern results for a whole document.

    Parameters
    ----------
    text
        Documentation text to search.
    patterns
        ``(label, regular expression)`` pairs.

    Returns
    -------
    tuple[PatternCheck, ...]
        One result per pattern, in the supplied order.
    """
    return tuple(
        PatternCheck(
            label=label,
            pattern=pattern,
            matched=bool(re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)),
        )
        for label, pattern in patterns
    )


def section_pattern_checks(
    text: str,
    heading: str,
    patterns: tuple[tuple[str, str], ...],
) -> tuple[PatternCheck, ...]:
    """Return pattern checks scoped to one level-two Markdown section.

    Parameters
    ----------
    text
        Documentation text to search.
    heading
        Section heading text, without the leading ``##``.
    patterns
        ``(label, regular expression)`` pairs.

    Returns
    -------
    tuple[PatternCheck, ...]
        One result per pattern, in the supplied order. Every pattern is
        matched against the extracted section body alone, so a ``.*`` under
        ``re.DOTALL`` cannot reach into a later level-two section. A missing
        heading leaves every pattern unmatched rather than raising.
    """
    try:
        section = section_after_heading(text, f"## {heading}")
    except ValueError:
        return tuple(
            PatternCheck(label=label, pattern=pattern, matched=False)
            for label, pattern in patterns
        )

    return pattern_checks(section, patterns)


def sections_pattern_checks(
    text: str,
    headings: tuple[str, ...],
    patterns: tuple[tuple[str, str], ...],
) -> tuple[PatternCheck, ...]:
    """Return pattern checks satisfied by any of several sections.

    Parameters
    ----------
    text
        Documentation text to search.
    headings
        Section headings to consider, without the leading ``##``.
    patterns
        ``(label, regular expression)`` pairs.

    Returns
    -------
    tuple[PatternCheck, ...]
        One result per pattern, matched when any listed section matches.
    """
    section_checks = tuple(
        section_pattern_checks(text, heading, patterns) for heading in headings
    )

    return tuple(
        PatternCheck(
            label=label,
            pattern=pattern,
            matched=any(checks[index].matched for checks in section_checks),
        )
        for index, (label, pattern) in enumerate(patterns)
    )


def missing_pattern_messages(checks: tuple[PatternCheck, ...]) -> tuple[str, ...]:
    """Return diagnostics for documentation contract patterns that missed.

    Parameters
    ----------
    checks
        Results returned by one of the pattern-check helpers.

    Returns
    -------
    tuple[str, ...]
        One message per unmatched pattern.
    """
    return tuple(
        f"expected documentation pattern {check.pattern!r} for {check.label}"
        for check in checks
        if not check.matched
    )


def redacted_anchor_snapshot(
    title: str,
    checks: tuple[PatternCheck, ...],
) -> str:
    """Return a snapshot projection that keeps anchors and redacts prose.

    Parameters
    ----------
    title
        Snapshot heading.
    checks
        Pattern results whose labels become the recorded anchors.

    Returns
    -------
    str
        The rendered snapshot text. Each anchor records ``present`` or
        ``missing`` from the check's own result, so the snapshot registers a
        contract that stops holding rather than asserting its own success.
    """
    anchor_lines = "\n".join(
        f"- {check.label}: {'present' if check.matched else 'missing'}"
        for check in checks
    )
    return f"# {title}\n\n## Redacted anchors\n\n{anchor_lines}\n"


def join_paragraph_lines(text: str) -> str:
    """Return text with physical line wraps normalised within paragraphs.

    Markdown list items are kept as standalone paragraphs rather than being
    folded into an adjacent prose paragraph, so each list anchor resolves to a
    distinct excerpt.

    Parameters
    ----------
    text
        Markdown section body.

    Returns
    -------
    str
        Paragraphs separated by blank lines, each on a single line.
    """
    bullet_pattern = re.compile(r"^([-*+]|\d+\.)\s+")
    paragraphs: list[str] = []
    paragraph_lines: list[str] = []

    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            if bullet_pattern.match(stripped):
                if paragraph_lines:
                    paragraphs.append(" ".join(paragraph_lines))
                    paragraph_lines = []
                paragraphs.append(stripped)
            else:
                paragraph_lines.append(stripped)
            continue

        if paragraph_lines:
            paragraphs.append(" ".join(paragraph_lines))
            paragraph_lines = []

    if paragraph_lines:
        paragraphs.append(" ".join(paragraph_lines))

    return "\n\n".join(paragraphs)


def extract_anchor_excerpt(section: str, snippet: str) -> str:
    """Return the first line of *section* containing *snippet* (case-folded).

    Parameters
    ----------
    section
        Markdown section body.
    snippet
        Literal text to locate.

    Returns
    -------
    str
        The containing line, or a ``<not found: ...>`` marker.
    """
    snippet_lower = snippet.casefold()
    for line in join_paragraph_lines(section).splitlines():
        if snippet_lower in line.casefold():
            return line.strip()
    return f"<not found: {snippet!r}>"


def documentation_anchor_snapshot(
    title: str,
    section: str,
    anchors: tuple[tuple[str, str, str], ...],
) -> str:
    """Return a snapshot projection derived from actual documentation content.

    For each anchor, the snippet is located in *section* and the containing
    line is recorded verbatim. The result is an independent oracle: it fails
    when documentation prose changes materially, and cannot be made to pass by
    modifying only the Python constant.

    Parameters
    ----------
    title
        Snapshot heading.
    section
        Markdown section body to quote from.
    anchors
        ``(label, description, snippet)`` triples.

    Returns
    -------
    str
        The rendered snapshot text.
    """
    lines = "\n".join(
        "\n".join(
            textwrap.wrap(
                f"- {label}: {extract_anchor_excerpt(section, snippet)}",
                width=80,
                subsequent_indent="  ",
            )
        )
        for label, _description, snippet in anchors
    )
    return f"# {title}\n\n## Documentation Anchors\n\n{lines}\n"


def render_snapshots(
    developers_guide: str | None = None,
    adr_002: str | None = None,
) -> dict[str, str]:
    """Return every registered snapshot projection.

    Parameters
    ----------
    developers_guide
        Developers' guide text; read from the repository when omitted.
    adr_002
        ADR-002 text; read from the repository when omitted.

    Returns
    -------
    dict[str, str]
        Snapshot file name mapped to its generated content.
    """
    guide = (
        developers_guide
        if developers_guide is not None
        else DEVELOPERS_GUIDE.read_text(encoding="utf-8")
    )
    adr = adr_002 if adr_002 is not None else ADR_002.read_text(encoding="utf-8")

    return {
        COLLECTION_BOUNDARY_SNAPSHOT: redacted_anchor_snapshot(
            "Developers' Guide: Collection Boundary",
            section_pattern_checks(
                guide, "Collection Boundary", DEVELOPERS_GUIDE_PATTERNS
            ),
        ),
        ROLE_VARIABLE_CONTRACTS_SNAPSHOT: documentation_anchor_snapshot(
            "Developers' Guide: Role Variable Contracts",
            section_after_heading(guide, "## Role Variable Contracts"),
            ROLE_VARIABLE_CONTRACT_SNAPSHOT_ANCHORS,
        ),
        ADR_002_SNAPSHOT: redacted_anchor_snapshot(
            "ADR-002: Collection Boundary",
            sections_pattern_checks(
                adr, ("Decision", "Consequences"), ADR_002_PATTERNS
            ),
        ),
    }
