"""Git checkouts hold work that idleness does not make disposable."""

from pathlib import Path

import pytest
from scratch_sweep.quarantine import Journal
from scratch_sweep.sweep import Candidate, Sweeper
from scratch_sweep_support import DAY, age, make_tree, reason, sweep

pytestmark = pytest.mark.usefixtures("aged_by_mtime")


def _sweep_removing_git(base: Path, tree: Path) -> None:
    """Sweep removing git."""
    Sweeper(Journal(base / "journal")).run([Candidate(str(tree), DAY, remove_git=True)])


@pytest.mark.parametrize("kind", ["directory", "file"])
def test_a_tree_holding_git_at_any_depth_is_kept(tmp_path: Path, kind: str) -> None:
    """A tree holding git at any depth is kept."""
    tree = make_tree(tmp_path)
    marker = tree / "a" / "b" / ".git"
    if kind == "directory":
        marker.mkdir()
    else:
        # A git directory that is there: one that is not keeps the tree.
        administration = tmp_path / "administration"
        administration.mkdir()
        marker.write_text(f"gitdir: {administration}\n")
    age(tree)
    assert reason(sweep(tmp_path, tree)) == "git", (
        "the tree was not kept for the expected reason"
    )
    assert (tree / "top").exists(), "something that had to survive is gone"
    _sweep_removing_git(tmp_path, tree)
    assert not tree.exists(), "the idle directory should have been removed"


def test_a_locked_worktree_is_kept_even_when_git_is_not(tmp_path: Path) -> None:
    """A locked worktree is kept even when git is not."""
    administration = tmp_path / "repository" / "worktrees" / "tree"
    administration.mkdir(parents=True)
    (administration / "locked").write_text("")
    tree = make_tree(tmp_path)
    (tree / ".git").write_text(f"gitdir: {administration}\n")
    age(tree)
    _sweep_removing_git(tmp_path, tree)
    assert (tree / "top").exists(), "something that had to survive is gone"
