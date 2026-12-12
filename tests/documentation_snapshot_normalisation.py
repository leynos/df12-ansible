"""Normalise documentation snapshots to logical Markdown records.

Snapshot comparisons must survive re-wrapping. The generators under
`documentation_contracts_rendering` emit Markdown wrapped at a fixed width,
but a Markdown formatter may legitimately choose different physical line
breaks for identical content. Normalising to logical records lets the
comparison track documentation meaning rather than line geometry.
"""

import re
import typing as typ

_SNAPSHOT_BULLET_PATTERN: typ.Final = re.compile(r"^(?:[-*+]|\d+\.)\s")
_SNAPSHOT_HEADING_PATTERN: typ.Final = re.compile(r"^#{1,6}\s")
# Two or more trailing spaces are a Markdown hard break: an author-intended
# line break inside a paragraph. It must not be mistaken for the incidental
# wrap point that `_normalise_snapshot` is designed to ignore.
_SNAPSHOT_HARD_BREAK_PATTERN: typ.Final = re.compile(r"\S {2,}$")


def _snapshot_record_kind(line: str) -> str:
    """Return the logical record kind a snapshot line opens.

    *line* is the raw snapshot line, so the heading test can see the line's
    own indentation rather than the indentation ``strip`` removed.

    Returns
    -------
    str
        One of ``"blank"``, ``"heading"``, ``"item"``, or ``"prose"``.
    """
    stripped = line.strip()
    if not stripped:
        return "blank"
    if _SNAPSHOT_HEADING_PATTERN.match(line):
        return "heading"
    if _SNAPSHOT_BULLET_PATTERN.match(stripped):
        return "item"
    return "prose"


def _normalise_snapshot(text: str) -> str:
    """Return snapshot text as logical records independent of physical wrapping.

    Headings, blank lines, and Markdown list-item markers open a new record, so
    section, paragraph, and list-item boundaries survive normalisation. Every
    other non-blank line continues the open record and is joined with a single
    space, which makes the comparison insensitive to where a generator or a
    Markdown formatter chose to break a physical line.

    A heading opens a record only when its ``#`` begins the line, as Markdown
    requires (markdownlint ``MD023``); a wrapped continuation line that happens
    to start with ``#`` therefore continues its record instead of splitting it.
    Reading an indented ``#`` as a heading would make one item compare unequal
    to itself purely because a formatter moved the wrap point.

    A Markdown hard break -- two or more trailing spaces -- closes the open
    record instead. The break is semantic rather than incidental, so a hard
    break followed by a continuation line stays distinct from ordinary
    wrapping of the same words.

    Returns
    -------
    str
        One logical record per line, terminated by a single newline.
    """
    records: list[str] = []
    pending: list[str] = []

    def flush_pending() -> None:
        """Emit any open record and reset the continuation buffer."""
        if pending:
            records.append(" ".join(pending))
            pending.clear()

    for raw_line in text.strip().splitlines():
        line = raw_line.strip()
        match _snapshot_record_kind(raw_line):
            case "prose" if pending:
                pending.append(line)
            case "blank":
                flush_pending()
                records.append("")
            case "heading":
                flush_pending()
                records.append(line)
            case _:
                flush_pending()
                pending.append(line)
        if _SNAPSHOT_HARD_BREAK_PATTERN.search(raw_line):
            flush_pending()
    flush_pending()
    return "\n".join(records) + "\n"
