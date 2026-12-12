"""Report the guard's findings, totality failures and baseline counts.

The report names the path, line and class of each finding and never the
matched text unless asked, because CI logs are retained.
"""

from __future__ import annotations

import collections
import dataclasses as dc
import typing as typ

from public_boundary_lists import PENDING, PRIVATE, PUBLIC

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from public_boundary_rules import Violation

__all__ = ["ROOT_LABEL", "ScanResult", "render_report"]

ROOT_LABEL: typ.Final = "(root)"


@dc.dataclass(frozen=True, slots=True)
class ScanResult:
    """The guard's verdict inputs: findings and totality failures."""

    violations: list[Violation]
    unclassified: list[str]
    ambiguous: list[tuple[str, tuple[str, ...]]]
    scanned: int = 0
    counts: dict[str, int] = dc.field(default_factory=dict)

    @property
    def is_total(self) -> bool:
        """Whether every tracked path matched exactly one list."""
        return not self.unclassified and not self.ambiguous


def _top_level(path: str) -> str:
    """Return the first path segment, or ``(root)`` for a top-level file.

    Returns
    -------
    str
        The directory name, or ``(root)``.
    """
    head, separator, _ = path.partition("/")
    return head if separator else ROOT_LABEL


def _counts(title: str, keys: cabc.Iterable[str]) -> list[str]:
    """Render a titled block of per-key counts, largest first.

    Returns
    -------
    list[str]
        The title line, then one indented ``key: count`` line per key.
    """
    tally = collections.Counter(keys)
    rows = sorted(tally.items(), key=lambda item: (-item[1], item[0]))
    return [title, *(f"  {key}: {count}" for key, count in rows)]


def render_report(result: ScanResult, *, show_matches: bool) -> list[str]:
    """Render findings, totality failures and the summary counts.

    Parameters
    ----------
    result : ScanResult
        The scan to report.
    show_matches : bool
        Whether to append the matched text to each finding.

    Returns
    -------
    list[str]
        The report's lines; no line carries matched text unless asked for.
    """
    lines = [
        f"{v.path}:{v.line}: {v.label}" + (f": {v.matched}" if show_matches else "")
        for v in result.violations
    ]
    lines += [f"unclassified: {path}" for path in result.unclassified]
    lines += [
        f"ambiguous: {path} matches {' and '.join(names)}"
        for path, names in result.ambiguous
    ]
    counts = result.counts
    lines.append(
        f"paths: {counts.get('tracked', 0)} tracked, {counts.get(PUBLIC, 0)} "
        f"public-bound, {counts.get(PRIVATE, 0)} private, "
        f"{counts.get(PENDING, 0)} split-pending"
    )
    lines.append(
        f"summary: {len(result.violations)} findings in {result.scanned} "
        "public-bound files"
    )
    lines += _counts("findings by class:", (v.label for v in result.violations))
    lines += _counts(
        "findings by top-level directory:",
        (_top_level(v.path) for v in result.violations),
    )
    return lines
