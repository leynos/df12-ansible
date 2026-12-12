"""The bundled sysdoctor files are gone and nothing refers to them.

The lody_diagnostics role installs the standalone tool from its own repository,
so the launchers and modules that used to sit in the role's ``files`` directory
must not return, and no gate list, manifest, workflow, test or guide may still
name them. Historical records (completed ExecPlans, the RFC and debugging notes)
keep their account of what was true when they were written and are exempt.

The search walks the tree rather than asking Git, so it runs unchanged in an
exported tree that has no history.
"""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

from coderabbit_cli_test_utils import REPO_ROOT

# Built from two halves so that this module does not name the path it forbids.
NEEDLE: typ.Final = ("lody_diagnostics/files/" + "sysdoctor").encode()
ROLE_FILES: typ.Final = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files"
)
# Directories that hold no source of this repository: caches, environments and
# Git's own data. Every dot directory is one of those except ``.github``, which
# holds the workflows and so must be searched.
SEARCHED_DOT_DIRECTORIES: typ.Final = frozenset({".github"})
EXCLUDED_DIRECTORIES: typ.Final = frozenset({"node_modules", "__pycache__"})
# Records of past decisions: they describe the files as they were.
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
    """Return the files under *root* that name the bundled sysdoctor files.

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


def sysdoctor_named_files(files: Path) -> list[str]:
    """Return the names in *files* that are sysdoctor launchers or modules.

    Parameters
    ----------
    files : Path
        The role's ``files`` directory, or a stand-in for it.

    Returns
    -------
    list[str]
        File names beginning ``sysdoctor``, sorted.
    """
    return sorted(path.name for path in files.glob("sysdoctor*"))


def test_no_tracked_file_names_the_bundled_files() -> None:
    """Nothing outside the historical records names the removed paths."""
    assert find_references(REPO_ROOT) == [], (
        "a file still names the bundled sysdoctor path"
    )


def test_the_role_ships_no_sysdoctor_file() -> None:
    """The role's files directory holds the Lody commands and nothing of sysdoctor."""
    assert ROLE_FILES.is_dir(), "the role must still ship the Lody commands"
    assert sysdoctor_named_files(ROLE_FILES) == [], (
        "sysdoctor is installed by uv, not copied from the role"
    )


def test_no_unit_test_of_the_tool_remains() -> None:
    """The tool's own tests live in its repository, not under ``tests/``."""
    assert (
        sorted(path.name for path in (REPO_ROOT / "tests").glob("test_sysdoctor_*"))
        == []
    ), "the tool's tests belong to leynos/sysdoctor"


def test_the_search_finds_a_planted_reference(tmp_path: Path) -> None:
    """Negative control: a reference outside the exemptions is reported."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_bytes(NEEDLE + b"_cli.py\n")
    (tmp_path / "Makefile").write_bytes(b"A = ok\n")

    assert find_references(tmp_path) == ["docs/guide.md"], (
        "a planted reference must be found"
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
    ], "only the historical prefixes may be exempt"


def test_the_directory_check_finds_a_planted_file(tmp_path: Path) -> None:
    """Negative control: a launcher or module planted in ``files`` is reported."""
    (tmp_path / "sysdoctor").write_bytes(b"#!/bin/sh\n")
    (tmp_path / "sysdoctor_host.py").write_bytes(b"")
    (tmp_path / "lody-session-tree").write_bytes(b"")

    assert sysdoctor_named_files(tmp_path) == ["sysdoctor", "sysdoctor_host.py"], (
        "the check must see launchers and modules and ignore the Lody commands"
    )
