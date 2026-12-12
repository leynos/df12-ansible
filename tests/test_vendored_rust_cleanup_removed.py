"""The vendored rust-cleanup package is gone and nothing refers to it.

The role installs the standalone tool from its own repository, so the copy that
used to live under ``python/`` must not return, and no gate list, manifest,
workflow, test or guide may still name it. Historical records (completed
ExecPlans, the RFC and debugging notes) keep their account of what was true when
they were written and are exempt.

The search walks the tree rather than asking Git, so it runs unchanged in an
exported tree that has no history.
"""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

from coderabbit_cli_test_utils import REPO_ROOT

# Built from two halves so that this module does not name the path it forbids.
NEEDLE: typ.Final = ("python/" + "rust_cleanup").encode()
# Directories that hold no source of this repository: caches, environments and
# Git's own data. Every dot directory is one of those except ``.github``, which
# holds the workflows and so must be searched.
SEARCHED_DOT_DIRECTORIES: typ.Final = frozenset({".github"})
EXCLUDED_DIRECTORIES: typ.Final = frozenset({"node_modules", "__pycache__"})
# Records of past decisions: they describe the package as it was.
HISTORICAL_PREFIXES: typ.Final = (
    "docs/execplans/",
    "docs/rfcs/",
    "docs/debugging/",
)


def _is_historical(relative: str) -> bool:
    """Return whether *relative* is a record the search leaves alone."""
    return relative.startswith(HISTORICAL_PREFIXES)


def _is_searched_directory(name: str) -> bool:
    """Return whether the walk descends into the directory called *name*."""
    if name in EXCLUDED_DIRECTORIES:
        return False
    return not name.startswith(".") or name in SEARCHED_DOT_DIRECTORIES


def find_references(root: Path) -> list[str]:
    """Return the files under *root* that name the vendored package.

    Parameters
    ----------
    root : Path
        Tree to search.

    Returns
    -------
    list[str]
        Root-relative paths, sorted; historical records are not reported.
    """
    found: list[str] = []
    for directory, subdirectories, filenames in os.walk(root):
        subdirectories[:] = [
            name for name in subdirectories if _is_searched_directory(name)
        ]
        for filename in filenames:
            path = Path(directory) / filename
            relative = path.relative_to(root).as_posix()
            if _is_historical(relative) or path.is_symlink():
                continue
            if NEEDLE in path.read_bytes():
                found.append(relative)
    return sorted(found)


def test_no_tracked_file_names_the_vendored_package() -> None:
    """Nothing outside the historical records names the removed directory."""
    assert find_references(REPO_ROOT) == [], (
        "the contract does not hold: find_references(REPO_ROOT) == []"
    )


def test_the_vendored_package_directory_is_gone() -> None:
    """The package tree does not exist, with or without files in it."""
    assert not (REPO_ROOT / "python").joinpath("rust_cleanup").exists(), (
        "the contract does not hold: not (REPO_ROOT / 'python').joinpath('rust_cleanup').exists()"
    )


def test_the_search_finds_a_planted_reference(tmp_path: Path) -> None:
    """Negative control: a reference outside the exemptions is reported."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_bytes(NEEDLE + b"/src\n")
    (tmp_path / "Makefile").write_bytes(b"A = ok\n")

    assert find_references(tmp_path) == ["docs/guide.md"], (
        "the contract does not hold: find_references(tmp_path) == ['docs/guide.md']"
    )


def test_the_search_leaves_historical_records_alone(tmp_path: Path) -> None:
    """The exemption is exactly the historical prefixes, not a wider net."""
    (tmp_path / "docs" / "execplans").mkdir(parents=True)
    (tmp_path / "docs" / "execplans" / "old.md").write_bytes(NEEDLE)
    (tmp_path / "docs" / "adrs").mkdir()
    (tmp_path / "docs" / "adrs" / "adr-0021-gate.md").write_bytes(NEEDLE)
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci.yml").write_bytes(NEEDLE)
    (tmp_path / ".cache").mkdir()
    (tmp_path / ".cache" / "blob").write_bytes(NEEDLE)

    assert find_references(tmp_path) == [
        ".github/ci.yml",
        "docs/adrs/adr-0021-gate.md",
    ], (
        "the contract does not hold: find_references(tmp_path) == ['.github/ci.yml', 'docs/adrs/adr-0021-ga"
    )
