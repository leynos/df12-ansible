"""Git worktree validation for the managed CodeGraph launcher."""

from __future__ import annotations

import argparse
import contextlib
import os
import pathlib
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed Git executable and argv only.
import typing as typ

from .common import (
    CATEGORY_FORBIDDEN_ROOT,
    CATEGORY_INVALID_WORKSPACE,
    CATEGORY_OUTSIDE_WORKTREE,
    CATEGORY_UNSUPPORTED_ARGUMENT,
    CATEGORY_UNSUPPORTED_ENGINE,
    ENGINE_INSTALL_DIR,
    _fail_before_connection,
)
from .lody_tree import _owner_home, _require_engine_readable, _require_lody_subtree

ENGINE_VERSION = "0.21.0"
ENGINE_MARKER = ".engine-version"
GIT_EXECUTABLE = "/usr/bin/git"
GIT_TIMEOUT_SECONDS = 3
GIT_REV_PARSE_ARGUMENTS = (
    "rev-parse",
    "--show-toplevel",
    "--is-inside-work-tree",
    "--is-inside-git-dir",
)
GIT_METADATA_FIELD_COUNT = 3
MODE_FLAGS = {"--mcp", "--connect", "--stdio"}
ARGUMENT_ERROR_CATEGORIES = {
    "argument --workspace/-w": CATEGORY_INVALID_WORKSPACE,
}


class _WorkspaceArgumentParser(argparse.ArgumentParser):
    """Keep argparse failures inside the launcher's diagnostic contract."""

    @typ.override
    def error(self, message: str) -> typ.Never:
        """Raise a stable launcher error instead of printing argparse usage.

        Raises
        ------
        _fail_before_connection
            If argparse reports a malformed or unsupported argument.
        """
        error_prefix = message.partition(":")[0]
        category = ARGUMENT_ERROR_CATEGORIES.get(
            error_prefix, CATEGORY_UNSUPPORTED_ARGUMENT
        )
        raise _fail_before_connection(category, f"{self.prog}: {message}")


def _parse_arguments(arguments: list[str]) -> list[str]:
    """Extract workspace paths and reject every unsupported option.

    Returns
    -------
    list[str]
        Explicit workspace arguments, in their original order.

    Raises
    ------
    _fail_before_connection
        If arguments are unsupported or select an empty workspace.
    """
    parser = _WorkspaceArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--workspace", "-w", action="append", default=[])
    for flag in MODE_FLAGS:
        parser.add_argument(flag, action="store_true")
    workspaces: list[str] = parser.parse_args(arguments).workspace
    if not all(map(str.strip, workspaces)):
        raise _fail_before_connection(
            CATEGORY_INVALID_WORKSPACE,
            "--workspace requires a non-empty repository path.",
        )
    return workspaces


def _git_environment() -> dict[str, str]:
    """Return a Git environment without caller-controlled repository overrides.

    Returns
    -------
    dict[str, str]
        Environment with Git discovery overrides removed.
    """
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    environment.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
    return environment


def _worktree_root(candidate: str | pathlib.Path) -> pathlib.Path:
    """Resolve one path to the root of its checked-out Git working tree.

    Returns
    -------
    pathlib.Path
        Canonical top-level directory of the checked-out worktree.

    """
    candidate_path = pathlib.Path(candidate).resolve()
    _validate_candidate_path(candidate_path)
    metadata = _git_worktree_metadata(candidate_path)
    root = _checked_out_worktree_root(candidate_path, metadata)
    _reject_forbidden_root(root)
    _require_lody_subtree(root)
    _require_engine_readable(root)
    return root


def _validate_candidate_path(candidate_path: pathlib.Path) -> None:
    """Reject non-directory candidates and paths inside a Git metadata tree.

    Raises
    ------
    _fail_before_connection
        If the candidate is not an existing directory or is Git metadata.
    """
    if ".git" in candidate_path.parts:
        raise _fail_before_connection(
            CATEGORY_OUTSIDE_WORKTREE,
            f"workspace path {str(candidate_path)!r} is inside Git metadata; "
            "Git metadata directories cannot be indexed.",
        )
    if not candidate_path.is_dir():
        raise _fail_before_connection(
            CATEGORY_INVALID_WORKSPACE,
            f"workspace path {str(candidate_path)!r} is not an existing directory.",
        )


def _git_worktree_metadata(candidate_path: pathlib.Path) -> tuple[str, str, str]:
    """Run bounded Git discovery and return its three worktree fields.

    Returns
    -------
    tuple[str, str, str]
        Top-level path, inside-worktree flag and inside-git-directory flag.

    Raises
    ------
    _fail_before_connection
        If Git cannot inspect the path or does not identify a worktree.
    """
    try:
        result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed executable and argv.
            [
                GIT_EXECUTABLE,
                "-C",
                str(candidate_path),
                *GIT_REV_PARSE_ARGUMENTS,
            ],
            capture_output=True,
            check=False,
            env=_git_environment(),
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise _fail_before_connection(
            CATEGORY_OUTSIDE_WORKTREE,
            f"Git could not inspect {str(candidate_path)!r}: {error}.",
        ) from error

    lines = result.stdout.splitlines()
    if (result.returncode, len(lines)) != (0, GIT_METADATA_FIELD_COUNT):
        detail = result.stderr.strip()[:240] or "Git returned no worktree metadata"
        raise _fail_before_connection(
            CATEGORY_OUTSIDE_WORKTREE,
            f"workspace path {str(candidate_path)!r} is not inside a Git working "
            f"tree ({detail}); bare repositories have no checked-out source.",
        )
    return lines[0], lines[1], lines[2]


def _checked_out_worktree_root(
    candidate_path: pathlib.Path,
    metadata: tuple[str, str, str],
) -> pathlib.Path:
    """Require Git to identify a worktree root outside its metadata directory.

    Returns
    -------
    pathlib.Path
        Canonical checked-out worktree root.

    Raises
    ------
    _fail_before_connection
        If Git reports a metadata directory or no checked-out worktree.
    """
    root_text, inside_worktree, inside_git_directory = metadata
    if (inside_worktree, inside_git_directory) != ("true", "false"):
        rule = {
            "true": "Git metadata directories cannot be indexed",
        }.get(inside_git_directory, "a checked-out Git working tree is required")
        raise _fail_before_connection(
            CATEGORY_OUTSIDE_WORKTREE,
            f"workspace path {str(candidate_path)!r} violates the rule that {rule}.",
        )
    return pathlib.Path(root_text).resolve()


def _reject_forbidden_root(root: pathlib.Path) -> None:
    """Refuse broad roots that would index a home tree or the filesystem.

    Raises
    ------
    _fail_before_connection
        If *root* is `/`, a home directory, or an ancestor of a home directory,
        through ``_fail_before_connection``.
    """
    homes = {pathlib.Path.home().resolve()}
    with contextlib.suppress(KeyError):
        homes.add(_owner_home().resolve())

    for home in homes:
        if root not in {home, *home.parents}:
            continue
        detail = {
            pathlib.Path("/"): "workspace root '/' is forbidden because it would "
            "index the filesystem.",
        }.get(
            root,
            f"workspace root {str(root)!r} is the home directory or an "
            f"ancestor of home {str(home)!r}.",
        )
        raise _fail_before_connection(
            CATEGORY_FORBIDDEN_ROOT,
            detail,
        )


def _resolve_workspace(arguments: list[str]) -> pathlib.Path:
    """Validate the invocation directory and every explicit workspace.

    Returns
    -------
    pathlib.Path
        The canonical root shared by the invocation and explicit workspaces.

    Raises
    ------
    _fail_before_connection
        If a workspace is invalid, through ``_fail_before_connection``.
    """
    roots = {_worktree_root(pathlib.Path.cwd())} | set(map(_worktree_root, arguments))
    if len(roots) != 1:
        rendered = ", ".join(sorted(str(root) for root in roots))
        raise _fail_before_connection(
            CATEGORY_INVALID_WORKSPACE,
            f"all workspace arguments must resolve to one Git worktree; got "
            f"{rendered!r}.",
        )
    return next(iter(roots))


def _enter_workspace(root: pathlib.Path) -> None:
    """Change to the validated repository root at the process boundary.

    Raises
    ------
    _fail_before_connection
        If the validated root cannot be entered.
    """
    try:
        os.chdir(root)
    except OSError as error:
        raise _fail_before_connection(
            CATEGORY_INVALID_WORKSPACE,
            f"resolved worktree root {str(root)!r} cannot be entered: {error}.",
        ) from error


def _require_engine_version() -> None:
    """Require the exact upstream attach and relay contract we implement.

    Raises
    ------
    _fail_before_connection
        If the installed package marker is missing or unsupported, through
        ``_fail_before_connection``.
    """
    # The marker lives beside the staged engine the *system* unit executes, not
    # in the caller's home: the engine's mount namespace replaces every home
    # with an empty tmpfs, so nothing under one is reachable to it.
    marker = pathlib.Path(ENGINE_INSTALL_DIR) / ENGINE_MARKER
    try:
        version = marker.read_text(encoding="ascii").strip()
    except OSError as error:
        raise _fail_before_connection(
            CATEGORY_UNSUPPORTED_ENGINE,
            f"engine marker {str(marker)!r} could not be read ({error}); install "
            f"CodeGraph {ENGINE_VERSION} or re-verify the attach contract before "
            "changing the version allow-list.",
        ) from error
    if version != ENGINE_VERSION:
        raise _fail_before_connection(
            CATEGORY_UNSUPPORTED_ENGINE,
            f"engine marker {str(marker)!r} is unsupported (found {version!r}); "
            "install "
            f"CodeGraph {ENGINE_VERSION} or re-verify the attach contract before "
            "changing the version allow-list.",
        )
