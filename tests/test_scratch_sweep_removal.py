"""What the sweep removes, and how idleness is measured."""

import os
import time
from pathlib import Path

import pytest
from scratch_sweep_support import (
    DAY,
    age,
    listing,
    make_tree,
    reason,
    sweep,
)

pytestmark = pytest.mark.usefixtures("aged_by_mtime")


def test_an_idle_tree_is_removed_with_its_size(tmp_path: Path) -> None:
    """An idle tree is removed with its size."""
    tree = make_tree(tmp_path)
    allocated = sum(p.lstat().st_blocks * 512 for p in (tree, *tree.rglob("*")))
    report = sweep(tmp_path, tree)
    assert not tree.exists(), "the idle directory should have been removed"
    assert report.removed == [(str(tree), allocated)], "the bytes are not reported"
    assert listing(tmp_path / "journal") == [], "the journal should be empty"


def test_an_idle_empty_directory_is_removed(tmp_path: Path) -> None:
    """An idle empty directory is removed."""
    empty = tmp_path / "empty"
    empty.mkdir()
    age(empty)
    sweep(tmp_path, empty)
    assert not empty.exists(), "the idle directory should have been removed"


def test_a_dry_run_changes_nothing(tmp_path: Path) -> None:
    """A dry run changes nothing."""
    tree = make_tree(tmp_path)
    before = (listing(tree), tree.stat().st_mtime_ns)
    report = sweep(tmp_path, tree, dry_run=True)
    assert [path for path, _ in report.removed] == [str(tree)], (
        "the sweep did not do what this case requires"
    )
    assert (listing(tree), tree.stat().st_mtime_ns) == before, (
        "the sweep did not do what this case requires"
    )


def test_a_new_file_many_levels_deep_keeps_the_tree(tmp_path: Path) -> None:
    """A new file many levels deep keeps the tree."""
    tree = make_tree(tmp_path)
    deep = tree / "a" / "b" / "c" / "d" / "e" / "f"
    deep.mkdir(parents=True)
    (deep / "new").write_text("x")
    age(tree)
    os.utime(deep / "new")
    before = listing(tree)
    assert reason(sweep(tmp_path, tree)) == "recent", (
        "the tree was not kept for the expected reason"
    )
    assert listing(tree) == before, "the directory does not hold what it should"


def test_reading_and_access_times_do_not_keep_a_tree(tmp_path: Path) -> None:
    """Reading and access times do not keep a tree."""
    tree = make_tree(tmp_path)
    file = tree / "a" / "b" / "file"
    file.read_text()
    listing(tree)
    os.utime(file, (time.time(), time.time() - 10 * DAY))
    sweep(tmp_path, tree)
    assert not tree.exists(), "the idle directory should have been removed"


def test_read_only_directories_of_an_idle_tree_are_removed(tmp_path: Path) -> None:
    """Read only directories of an idle tree are removed."""
    tree = make_tree(tmp_path)
    for directory in (tree / "a" / "b", tree / "a"):
        directory.chmod(0o555)
    sweep(tmp_path, tree)
    assert not tree.exists(), "the idle directory should have been removed"


def test_a_symlink_is_removed_and_its_target_is_not(tmp_path: Path) -> None:
    """A symlink is removed and its target is not."""
    outside = make_tree(tmp_path, "outside")
    outside.chmod(0o755)
    before = listing(outside)
    tree = make_tree(tmp_path)
    (tree / "to-directory").symlink_to(outside)
    (tree / "to-file").symlink_to(outside / "top")
    age(tree)
    sweep(tmp_path, tree)
    assert not tree.exists(), "the idle directory should have been removed"
    assert listing(outside) == before, "the directory does not hold what it should"


def test_a_top_level_file_or_symlink_is_never_a_candidate(tmp_path: Path) -> None:
    """A top level file or symlink is never a candidate."""
    outside = make_tree(tmp_path, "outside")
    file = tmp_path / "file"
    file.write_text("x")
    link = tmp_path / "link"
    link.symlink_to(outside)
    age(file)
    age(link)
    report = sweep(tmp_path, file, link)
    assert [why for _, why in report.kept] == ["not-a-directory"] * 2, (
        "the sweep did not do what this case requires"
    )
    assert file.exists(), "something that had to survive is gone"
    assert link.is_symlink(), "something that had to survive is gone"
    assert (outside / "top").exists(), "something that had to survive is gone"
