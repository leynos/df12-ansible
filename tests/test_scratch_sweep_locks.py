"""A worktree lock, or a scratch directory, that cannot be looked at.

"Cannot find the lock" is not "there is no lock": a linked worktree is removed
only when its git directory is there to be looked into and holds none.
"""

import collections.abc as cabc
import errno
import os
from pathlib import Path

import pytest
from scratch_sweep import cli
from scratch_sweep.quarantine import Journal
from scratch_sweep.sweep import Candidate, Report, Sweeper
from scratch_sweep_support import DAY, age, make_tree, reason

pytestmark = pytest.mark.usefixtures("aged_by_mtime")

_NOT_AS_ROOT = pytest.mark.skipif(
    os.geteuid() == 0, reason="permissions do not bind root"
)


def _administration(base: Path) -> Path:
    """Return the git directory of a linked worktree, unlocked."""
    found = base / "repository" / "worktrees" / "tree"
    found.mkdir(parents=True)
    return found


def _worktree(base: Path, pointer: str) -> Path:
    """Return an idle tree whose ``.git`` file holds ``pointer``."""
    tree = make_tree(base)
    (tree / ".git").write_text(f"gitdir: {pointer}\n")
    age(tree)
    return tree


def _sweep(base: Path, tree: Path) -> Report:
    """Sweep the tree, removing git."""
    sweeper = Sweeper(Journal(base / "journal"))
    return sweeper.run([Candidate(str(tree), DAY, remove_git=True)])


def _kept(base: Path, tree: Path) -> str:
    """Return why the tree stayed, having checked that it did."""
    why = reason(_sweep(base, tree))
    assert (tree / "top").exists(), "something that had to survive is gone"
    return why


def test_an_unlocked_worktree_is_removed(tmp_path: Path) -> None:
    """The git directory is there and holds no lock."""
    tree = _worktree(tmp_path, str(_administration(tmp_path)))
    _sweep(tmp_path, tree)
    assert not tree.exists(), "the idle worktree should have been removed"


def test_a_lock_that_is_a_dangling_link_still_locks(tmp_path: Path) -> None:
    """The name is there, whatever it points at."""
    administration = _administration(tmp_path)
    (administration / "locked").symlink_to(tmp_path / "nowhere")
    tree = _worktree(tmp_path, str(administration))
    assert _kept(tmp_path, tree) == "git-locked", "the lock was not seen"


@pytest.mark.parametrize(
    "pointer",
    ["{}/unmounted/.git/worktrees/tree", "{}/a-file", "{}/nul\0byte"],
    ids=["missing", "not-a-directory", "unusable"],
)
def test_a_worktree_whose_git_directory_is_not_there_is_kept(
    tmp_path: Path, pointer: str
) -> None:
    """The main copy may be on a disk that is not mounted."""
    (tmp_path / "a-file").write_text("data")
    tree = _worktree(tmp_path, pointer.format(tmp_path))
    assert _kept(tmp_path, tree) == "unreadable", "an unseen lock counted as none"


@_NOT_AS_ROOT
def test_a_git_directory_that_cannot_be_searched_keeps_the_tree(
    tmp_path: Path,
) -> None:
    """The lock is there and cannot be looked up."""
    administration = _administration(tmp_path)
    (administration / "locked").write_text("")
    tree = _worktree(tmp_path, str(administration))
    administration.chmod(0)
    try:
        assert _kept(tmp_path, tree) == "unreadable", "an unseen lock counted as none"
    finally:
        administration.chmod(0o700)


def _failing(
    real: cabc.Callable[..., object], name: str, code: int
) -> cabc.Callable[..., object]:
    """Wrap a call so that it fails for paths ending in ``name``."""

    def call(path: object, *args: object, **kwargs: object) -> object:
        """Fail for the chosen path, else do the real thing."""
        if isinstance(path, str) and Path(path).name == name:
            raise OSError(code, os.strerror(code), path)
        return real(path, *args, **kwargs)

    return call


@pytest.mark.parametrize("code", [errno.EACCES, errno.EIO])
@pytest.mark.parametrize(
    "looked", [("stat", "locked"), ("open", "admin")], ids=["lock", "gitdir"]
)
def test_an_error_looking_for_the_lock_keeps_the_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    looked: tuple[str, str],
    code: int,
) -> None:
    """Only "no such file" for the lock itself means unlocked."""
    administration = tmp_path / "repository" / "admin"
    administration.mkdir(parents=True)
    tree = _worktree(tmp_path, str(administration))
    call, name = looked
    monkeypatch.setattr(os, call, _failing(getattr(os, call), name, code))
    assert _kept(tmp_path, tree) == "unreadable", "an unseen lock counted as none"


@_NOT_AS_ROOT
def test_a_match_that_cannot_be_looked_at_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A directory that can be listed but not searched hides what it holds."""
    parent = tmp_path / "scratch"
    tree = make_tree(parent)
    config = tmp_path / "conf"
    config.write_text(f"{parent}/* 1\n")
    state = tmp_path / "state"
    parent.chmod(0o600)
    try:
        status = cli.main([
            "--verbose",
            "--config",
            str(config),
            "--state-directory",
            str(state),
        ])
    finally:
        parent.chmod(0o700)
    out, err = capsys.readouterr()

    assert status == 0, err
    assert f"kept: {tree} (error: Permission denied)" in out, out
    assert str(tree) in err, err
    assert "kept 1" in out, out
