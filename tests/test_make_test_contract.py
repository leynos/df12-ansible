"""Check that ``make test`` collects obvious non-Podman tests.

This module verifies the repository contract that ``make test`` runs every
visible in-repo ``test_*.py`` file outside Molecule scenario trees. The test is
a lightweight sanity check used by the normal pytest suite; it compares a
pathlib traversal against the pytest roots declared in the Makefile recipe.
"""

from __future__ import annotations

from pathlib import Path

from makefile_report import recipe_pytest_paths

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_test_pytest_paths() -> list[Path]:
    """Return the pytest roots ``make test`` runs."""
    return recipe_pytest_paths(REPO_ROOT / "Makefile", "test")


def _obvious_non_podman_test_files() -> set[Path]:
    """Return obvious visible repository tests that belong to ``make test``."""
    obvious_tests: set[Path] = set()
    for path in REPO_ROOT.rglob("test_*"):
        if not path.is_file():
            continue
        if not path.name.startswith("test_") or path.suffix != ".py":
            continue
        relative_parts = path.relative_to(REPO_ROOT).parts
        if any(part.startswith(".") for part in relative_parts):
            continue
        if "molecule" in relative_parts:
            continue
        obvious_tests.add(path.resolve())
    return obvious_tests


def test_make_test_collects_obvious_non_podman_test_files() -> None:
    """Sanity check that ``make test`` does not miss obvious test files.

    This deliberately compares against a simple pathlib traversal. It is not
    an exhaustive pytest collection proof; it catches misplaced in-repo test
    files that are outside the non-Podman roots promised by the ``make test``
    contract.
    """
    obvious_tests = _obvious_non_podman_test_files()
    make_test_roots = [path.resolve() for path in _make_test_pytest_paths()]

    missed = sorted(
        path.relative_to(REPO_ROOT)
        for path in obvious_tests
        if not any(
            path == root or path.is_relative_to(root) for root in make_test_roots
        )
    )
    assert missed == [], (
        "make test should collect every obvious non-Podman test_*.py file; "
        f"missed {missed!r}"
    )
