"""Prepare private Git cache directories without changing operator-owned paths."""

from __future__ import annotations

import os
import stat
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors as repo_errors,
)

PRIVATE_DIRECTORY_MODE = 0o700


def _validate_directory(directory: Path) -> None:
    """Require an existing directory owned privately by the effective user."""
    details = directory.lstat()
    has_private_ownership = (
        details.st_uid == os.geteuid()
        and stat.S_IMODE(details.st_mode) == PRIVATE_DIRECTORY_MODE
    )
    if not stat.S_ISDIR(details.st_mode) or not has_private_ownership:
        repo_errors.reject(
            f"Skill cache directory {directory} must be a private 0700 directory "
            "owned by the managed user; choose a dedicated cache directory"
        )


def _prepare_directory(directory: Path, *, check_mode: bool) -> None:
    """Create a missing private directory or validate existing operator state."""
    if directory.is_symlink():
        repo_errors.reject(f"Skill cache directories must not be symlinks: {directory}")
    if check_mode:
        if directory.exists():
            _validate_directory(directory)
        return
    try:
        directory.mkdir(mode=PRIVATE_DIRECTORY_MODE, parents=True)
    except FileExistsError:
        _validate_directory(directory)
    else:
        # Only our new directory may need correction for a restrictive umask.
        directory.chmod(PRIVATE_DIRECTORY_MODE)


def prepare_cache_directory(path: Path, *, check_mode: bool = False) -> None:
    """Prepare the private cache root and its shared lock directory.

    Parameters
    ----------
    path
        Expanded cache root for the managed user.
    check_mode
        Validate existing directories without creating missing directories.

    Notes
    -----
    Validation raises ``SkillRepositoryError`` (a ``ValueError`` subclass) if
    either directory is a symlink, is not a directory, has a mode other than
    ``0700``, or belongs to another effective user.

    Existing directories retain their permissions and ownership. Only newly
    created cache and lock directories are set to ``0700``. This policy applies
    to Git cache roots and publication mutexes, not native skill destinations.
    """
    for directory in (path, path / "locks"):
        _prepare_directory(directory, check_mode=check_mode)
