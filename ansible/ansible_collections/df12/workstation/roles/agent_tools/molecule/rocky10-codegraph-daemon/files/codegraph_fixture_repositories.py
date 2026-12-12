"""Locate the seeded Lody worktrees the Molecule clients attach to."""

from __future__ import annotations

import typing as typ

from codegraph_fixture_systemd import OWNER_HOME

if typ.TYPE_CHECKING:
    import pathlib

LODY_REPOS = OWNER_HOME / ".lody" / "repos"
# Names contain spaces on purpose: the launcher, the relay and the engine's
# attach frame must all carry such paths without shell re-parsing.
FIRST_WORKTREE = LODY_REPOS / "project one" / "worktrees" / "alpha tree"
SECOND_WORKTREE = LODY_REPOS / "project one" / "worktrees" / "beta tree"
THIRD_WORKTREE = LODY_REPOS / "project two" / "worktrees" / "gamma tree"
NESTED_SOURCE = FIRST_WORKTREE / "src" / "nested"


def seeded_repositories() -> tuple[pathlib.Path, ...]:
    """Return the migrated Lody checkouts the prepare play created.

    The prepare play creates them as the owner under ``~/.lody/repos`` before
    the shared-storage migration, so reaching them here also proves the
    migration kept their paths.

    Returns
    -------
    tuple[pathlib.Path, ...]
        A nested source directory, two linked worktrees of one repository and a
        linked worktree of a second repository.

    Raises
    ------
    RuntimeError
        If a seeded checkout is missing, which means the migration lost it.
    """
    repositories = (NESTED_SOURCE, FIRST_WORKTREE, SECOND_WORKTREE, THIRD_WORKTREE)
    missing = [str(path) for path in repositories if not path.is_dir()]
    if missing:
        message = f"seeded Lody checkouts are missing after migration: {missing}"
        raise RuntimeError(message)
    return repositories
