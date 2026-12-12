"""Pin the repository ignore rules for uv's nested storage.

Interrogate reads no ``.gitignore``, so ``[tool.interrogate]`` carries its own
exclusions. Git still has to hide the same directories: uv writes a nested
``.gitignore`` inside every cache it creates, and a cache left beside a role
must stay out of ``git status`` even where that nested file is absent or
ignored. The root patterns are deliberately unanchored so they match at any
depth, without also hiding a first-party directory that merely shares the
prefix.
"""

from __future__ import annotations

import subprocess
import typing as typ
from pathlib import PurePosixPath

import pytest
from coderabbit_cli_test_utils import REPO_ROOT

UV_STORAGE_DIRECTORIES: typ.Final = (".uv-cache", ".uv-tools")
# A site role and a collection role, so the contract covers both layout shapes.
# Git paths are POSIX regardless of the host, so build them as POSIX paths.
ROLE_PATHS: typ.Final = (
    PurePosixPath("ansible/roles/example_role"),
    PurePosixPath("ansible/ansible_collections/df12/agent_configs/roles/example_role"),
)
# Directory names that only share uv's prefix must stay in scope for Git, just
# as Interrogate's separator-bounded patterns keep them in scope.
LOOKALIKE_DIRECTORIES: typ.Final = (".uv-cache-other", ".uv-tools-other")

IGNORED_PATHS: typ.Final = tuple(
    (role / storage / "payload.py").as_posix()
    for role in ROLE_PATHS
    for storage in UV_STORAGE_DIRECTORIES
)
KEPT_PATHS: typ.Final = tuple(
    (ROLE_PATHS[0] / lookalike / "module.py").as_posix()
    for lookalike in LOOKALIKE_DIRECTORIES
)


def _is_ignored(relative_path: str) -> bool:
    """Report whether Git's ignore rules hide a path that need not exist."""
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--", relative_path],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in {0, 1}, (
        f"git check-ignore failed for {relative_path!r}: {result.stderr}"
    )
    return result.returncode == 0


@pytest.mark.parametrize("relative_path", IGNORED_PATHS)
def test_nested_uv_storage_is_ignored(relative_path: str) -> None:
    """A uv cache beside a role stays untracked at any depth."""
    assert _is_ignored(relative_path), (
        f"{relative_path!r} must be ignored so a stray uv cache stays out of Git"
    )


@pytest.mark.parametrize("relative_path", KEPT_PATHS)
def test_uv_storage_lookalike_stays_visible(relative_path: str) -> None:
    """A directory sharing uv's prefix is not hidden by the ignore rules."""
    assert not _is_ignored(relative_path), (
        f"{relative_path!r} must stay visible; the patterns are directory-exact"
    )
