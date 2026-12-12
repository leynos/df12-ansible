"""Compare and persist the documentation-contract snapshots.

:mod:`documentation_projection` renders the snapshots; this module decides
whether a rendered snapshot agrees with the committed one, and writes it when
a maintainer asks. Comparison normalises top-level list wrapping first,
because the Markdown formatter is free to rewrap a committed snapshot without
changing its meaning.

Importing this module has no side effects. The command line runs only under
``__main__``:

``python tests/documentation_snapshots.py --check`` compares and exits
nonzero with a unified diff; ``--write`` regenerates. ``make docs-snapshots``
wraps the write mode. Continuous integration stays in check-only mode -- the
pytest suite compares but never writes.
"""

from __future__ import annotations

import argparse
import difflib
import sys
import typing as typ
from pathlib import Path

from documentation_projection import SNAPSHOT_NAMES, render_snapshots
from documentation_snapshot_normalisation import _normalise_snapshot

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_DIR = REPO_ROOT / "tests/__snapshots__"
# documentation_projection.extract_anchor_excerpt emits this prefix when an
# anchor snippet is absent from the documentation. Such a projection records
# the lookup failure rather than the documented rule, so it must never be
# committed as a snapshot.
_MISSING_ANCHOR_MARKER = "<not found: "


def _snapshot_diff(name: str, expected: str, actual: str) -> str:
    """Return a unified diff between a committed and a generated snapshot.

    Parameters
    ----------
    name
        Snapshot file name.
    expected
        Committed snapshot content.
    actual
        Newly generated snapshot content.

    Returns
    -------
    str
        A unified diff of the normalised texts, empty when they agree.
    """
    expected_lines = _normalise_snapshot(expected).splitlines(keepends=True)
    actual_lines = _normalise_snapshot(actual).splitlines(keepends=True)
    if expected_lines == actual_lines:
        return ""
    return "".join(
        difflib.unified_diff(
            expected_lines,
            actual_lines,
            fromfile=f"committed/{name}",
            tofile=f"generated/{name}",
        )
    )


def check_snapshots(snapshot_dir: Path = SNAPSHOT_DIR) -> list[str]:
    """Return a unified diff for every snapshot that is out of date.

    Parameters
    ----------
    snapshot_dir
        Directory holding the committed snapshots.

    Returns
    -------
    list[str]
        One diff per stale or missing snapshot; empty when all match.
    """
    diffs: list[str] = []
    for name, actual in render_snapshots().items():
        path = snapshot_dir / name
        expected = path.read_text(encoding="utf-8") if path.is_file() else ""
        diff = _snapshot_diff(name, expected, actual)
        if diff:
            diffs.append(diff)
    return diffs


def write_snapshots(snapshot_dir: Path = SNAPSHOT_DIR) -> list[str]:
    """Write every registered snapshot, returning the names that changed.

    Parameters
    ----------
    snapshot_dir
        Directory holding the committed snapshots.

    Returns
    -------
    list[str]
        Names of snapshots whose content was updated.

    Raises
    ------
    ValueError
        If any rendered snapshot still contains an unresolved anchor marker.
        Every snapshot is rendered and validated before the first write, so a
        failure leaves the committed snapshots untouched.
    """
    rendered = render_snapshots()
    missing = [
        name for name, actual in rendered.items() if _MISSING_ANCHOR_MARKER in actual
    ]
    if missing:
        message = "refusing to write snapshots with unresolved anchors: " + ", ".join(
            sorted(missing)
        )
        raise ValueError(message)

    updated: list[str] = []
    for name, actual in rendered.items():
        path = snapshot_dir / name
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if current == actual:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(actual, encoding="utf-8")
        updated.append(name)
    return updated


class SnapshotComparison(typ.NamedTuple):
    """Result of comparing rendered documentation output with a snapshot."""

    name: str
    path: Path
    actual: str
    expected: str

    @property
    def matched(self) -> bool:
        """Whether the normalised snapshot content matches.

        Returns
        -------
        bool
            True when the wrapping-insensitive comparison succeeds.
        """
        return _normalise_snapshot(self.actual) == _normalise_snapshot(self.expected)

    @property
    def message(self) -> str:
        """Diagnostic for a snapshot mismatch.

        Returns
        -------
        str
            Guidance naming the stale snapshot file.
        """
        return (
            f"documentation output changed; {self.path} is stale. "
            "Run `make docs-snapshots` if the change is intentional."
        )


class SnapshotDocument(typ.NamedTuple):
    """Checked-in documentation snapshot loaded at the fixture boundary."""

    name: str
    path: Path
    content: str


class DocumentationPaths(typ.NamedTuple):
    """Documentation paths injected into contract tests."""

    adr_002: Path
    developers_guide: Path
    snapshot_dir: Path


class DocumentationTexts(typ.NamedTuple):
    """Documentation content loaded at the fixture boundary."""

    adr_002: str
    developers_guide: str


def read_text(path: Path, description: str) -> str:
    """Read UTF-8 text with context for documentation contract failures.

    Parameters
    ----------
    path : Path
        File to read.
    description : str
        Human-readable name used in the failure message.

    Returns
    -------
    str
        The file's contents.

    Raises
    ------
    AssertionError
        Raised when the file cannot be read.
    """
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        message = f"failed to read {description} at {path}"
        raise AssertionError(message) from exc


def snapshot_comparison(
    snapshot: SnapshotDocument,
    actual: str,
) -> SnapshotComparison:
    """Return the checked-in snapshot comparison for rendered output.

    Parameters
    ----------
    snapshot : SnapshotDocument
        The committed snapshot.
    actual : str
        Freshly rendered projection.

    Returns
    -------
    SnapshotComparison
        The pairing used to report drift.
    """
    return SnapshotComparison(
        name=snapshot.name,
        path=snapshot.path,
        actual=actual,
        expected=snapshot.content,
    )


def main(argv: list[str] | None = None) -> int:
    """Run the snapshot maintenance command line.

    Parameters
    ----------
    argv
        Argument list, defaulting to ``sys.argv[1:]``.

    Returns
    -------
    int
        ``0`` on success, ``1`` when ``--check`` finds a stale snapshot.
    """
    parser = argparse.ArgumentParser(
        description="Check or regenerate documentation-contract snapshots.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="compare generated projections with committed snapshots",
    )
    mode.add_argument(
        "--write",
        action="store_true",
        help="regenerate the registered snapshots after an intentional change",
    )
    arguments = parser.parse_args(argv)

    if arguments.check:
        diffs = check_snapshots(SNAPSHOT_DIR)
        if not diffs:
            print(f"documentation snapshots are current ({len(SNAPSHOT_NAMES)} files)")
            return 0
        for diff in diffs:
            print(diff, end="")
        print(
            "\ndocumentation snapshots are stale; "
            "run `make docs-snapshots` if the change is intentional",
            file=sys.stderr,
        )
        return 1

    updated = write_snapshots(SNAPSHOT_DIR)
    if updated:
        print("updated: " + ", ".join(updated))
    else:
        print("documentation snapshots already current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
