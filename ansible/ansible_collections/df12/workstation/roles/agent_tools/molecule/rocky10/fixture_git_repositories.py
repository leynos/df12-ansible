#!/usr/bin/env python3
"""Build isolated local Git sources for Rocky 10 Molecule."""

from __future__ import annotations

import stat
import sys
import typing as typ
from pathlib import Path

from fixture_git_runner import FixtureGit
from fixture_git_support import (
    EXECUTABLE_MODE,
    FIXTURE_REPOSITORIES,
    HELPER_EXECUTABLES,
    REGULAR_FILE_MODE,
    SUBAGENT_MANIFEST,
    SUBAGENT_SCRIPTS,
    CalledProcessError,
    expected_pack_files,
    fixture_git_environment,
    resolve_fixture_git_binary,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

BUILD_COMMAND = "build"
BUILD_ARGUMENT_COUNT = 2
CLI_USAGE_FAILURE = 2
BUILD_USAGE = "usage: fixture_git_repositories.py build GIT_ROOT"


def _write_file(path: Path, content: bytes, mode: int) -> bool:
    """Write a fixture file only when its bytes or executable mode differ.

    Returns
    -------
    bool
        Whether file bytes or mode changed.
    """
    is_content_equal = path.exists() and path.read_bytes() == content
    if is_content_equal and stat.S_IMODE(path.stat().st_mode) == mode:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(mode)
    return True


def _write_skill_pack(repository: Path, root: str, name: str) -> bool:
    """Create one complete pack with nested, binary, and executable files.

    Returns
    -------
    bool
        Whether any expected file bytes or modes changed.
    """
    changed = False
    for relative, (content, mode) in expected_pack_files(name).items():
        changed = (
            _write_file(
                repository / root / name / relative,
                content,
                mode,
            )
            or changed
        )
    return changed


def _write_helper_runtime(repository: Path) -> bool:
    """Stage helper binaries, subagent scripts and the manifest for the role.

    Returns
    -------
    bool
        Whether any helper, script or manifest bytes or modes changed.
    """
    changed = False
    for name in HELPER_EXECUTABLES:
        changed = (
            _write_file(
                repository / name,
                b"#!/bin/sh\nexit 0\n",
                EXECUTABLE_MODE,
            )
            or changed
        )
    for name, content in SUBAGENT_SCRIPTS.items():
        changed = (
            _write_file(
                repository / "agents" / "scripts" / name,
                content,
                REGULAR_FILE_MODE,
            )
            or changed
        )
    return (
        _write_file(
            repository / "agents" / "subagents.yml",
            SUBAGENT_MANIFEST,
            REGULAR_FILE_MODE,
        )
        or changed
    )


def _commit_repository(git: FixtureGit, repository: Path) -> bool:
    """Commit fixture files on ``main`` only when the tree changed.

    Returns
    -------
    bool
        Whether a commit was created for changed staged files.

    Raises
    ------
    CalledProcessError
        If a Git command fails for a reason other than an empty staged diff.
    """
    git.run(("add", "--all"), repository)
    staged = git.run(
        ("diff", "--cached", "--quiet"),
        repository,
        check=False,
    )
    if staged.returncode == 0:
        return False
    if staged.returncode != 1:
        raise CalledProcessError(staged.returncode, staged.args)
    git.run(
        ("commit", "--message", "Add agent skill fixture packs"),
        repository,
    )
    return True


def _ensure_main_repository(git: FixtureGit, repository: Path) -> None:
    """Initialize a source root or select its main branch before writing files."""
    repository.mkdir(parents=True, exist_ok=True)
    if not (repository / ".git").exists():
        git.run(
            ("init", "--initial-branch=main", str(repository)),
            repository=None,
        )
        return
    current_branch = git.output(("rev-parse", "--abbrev-ref", "HEAD"), repository)
    if current_branch != "main":
        git.run(("checkout", "-B", "main"), repository)


def _tag_browser_release(git: FixtureGit, repository: Path) -> bool:
    """Pin the browser fixture's release tag to the committed skill pack.

    Returns
    -------
    bool
        Whether the release tag was created or moved to the current commit.
    """
    head = git.output(("rev-parse", "HEAD"), repository)
    tagged = git.run(
        ("rev-parse", "--verify", "refs/tags/v0.34.0^{commit}"),
        repository,
        check=False,
    )
    if tagged.returncode == 0 and tagged.stdout.strip() == head:
        return False
    git.run(("tag", "--force", "v0.34.0", head), repository)
    return True


def build_fixture_repositories(git_root: Path) -> bool:
    """Create and commit the six local repositories used by the Rocky 10 role.

    Parameters
    ----------
    git_root : pathlib.Path
        Disposable managed-user ``~/git`` directory for the Molecule instance.

    Returns
    -------
    bool
        Whether repository content or the pinned browser tag changed.

    Notes
    -----
    FileNotFoundError
        If Git is unavailable in the constrained system lookup path.
    CalledProcessError
        If a local Git operation fails.
    """
    git = FixtureGit(resolve_fixture_git_binary(), fixture_git_environment())
    changes: list[bool] = []
    for name, root, packs in FIXTURE_REPOSITORIES:
        repository = git_root / name
        _ensure_main_repository(git, repository)
        changes.extend(_write_skill_pack(repository, root, pack) for pack in packs)
        if name == "agent-helper-scripts":
            changes.append(_write_helper_runtime(repository))
        changes.append(_commit_repository(git, repository))
        if name == "agent-browser":
            changes.append(_tag_browser_release(git, repository))
    return any(changes)


def main(arguments: cabc.Sequence[str] | None = None) -> int:
    """Build fixture repositories at the supplied managed-user Git root.

    Parameters
    ----------
    arguments : collections.abc.Sequence of str or None, optional
        CLI mode and Git root, defaulting to ``sys.argv[1:]``.

    Returns
    -------
    int
        Zero after all fixture repositories and the browser release tag exist.

    Notes
    -----
    FileNotFoundError
        If Git is unavailable in the constrained system lookup path.
    CalledProcessError
        If a local Git operation fails.
    """
    values = list(sys.argv[1:] if arguments is None else arguments)
    if len(values) != BUILD_ARGUMENT_COUNT or values[0] != BUILD_COMMAND:
        print(BUILD_USAGE, file=sys.stderr)
        return CLI_USAGE_FAILURE
    changed = build_fixture_repositories(Path(values[1]))
    print(f"changed={'true' if changed else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
