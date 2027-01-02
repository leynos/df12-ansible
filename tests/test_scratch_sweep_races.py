"""Changes made while a sweep is under way."""

import os
from pathlib import Path

import pytest
from scratch_sweep import quarantine
from scratch_sweep.tree import Inventory
from scratch_sweep_support import Meddler, age, listing, make_tree, reason, sweep

pytestmark = pytest.mark.usefixtures("aged_by_mtime")


@pytest.mark.parametrize("scan", [2, 3], ids=["before-rename", "after-rename"])
def test_a_tree_modified_after_inspection_is_kept_whole(
    tmp_path: Path, scan: int
) -> None:
    """A tree modified after inspection is kept whole."""
    tree = make_tree(tmp_path)
    moved: list[Path] = []

    def modify() -> None:
        # The tree is under its quarantine name by the third scan.
        """Modify."""
        (current,) = [p for p in tmp_path.iterdir() if (p / "a").is_dir()]
        moved.append(current)
        (current / "a" / "b" / "late").write_text("x")

    report = sweep(tmp_path, tree, host=Meddler(at=scan, act=modify))
    assert reason(report) in {"recent", "changed"}, (
        "the tree was not kept for the expected reason"
    )
    assert listing(tree) == ["a", "a/b", "a/b/file", "a/b/late", "top"], (
        "the directory does not hold what it should"
    )
    assert [p.name.startswith(".sweeping-") for p in moved] == [scan == 3], (
        "the sweep did not do what this case requires"
    )


def test_an_old_file_moved_in_after_the_rename_is_noticed(tmp_path: Path) -> None:
    """An old file moved in after the rename is noticed."""
    tree = make_tree(tmp_path)
    arrival = tmp_path / "arrival"
    arrival.write_text("x")
    age(arrival)

    def move_in() -> None:
        """Move in."""
        (current,) = tmp_path.glob(".sweeping-*")
        arrival.rename(current / "a" / "arrival")
        age(current / "a")  # leave no time for the age rule to see

    report = sweep(tmp_path, tree, host=Meddler(at=3, act=move_in))
    assert reason(report) == "changed", "the tree was not kept for the expected reason"
    assert (tree / "a" / "arrival").exists(), "something that had to survive is gone"
    assert (tree / "top").exists(), "something that had to survive is gone"


def test_a_replaced_candidate_is_never_renamed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replaced candidate is never renamed."""
    tree = make_tree(tmp_path)
    renames: list[object] = []
    monkeypatch.setattr(
        "scratch_sweep.judging.rename_exclusive", lambda *a: renames.append(a)
    )

    def replace() -> None:
        """Replace."""
        tree.rename(tmp_path / "elsewhere")
        make_tree(tmp_path)

    report = sweep(tmp_path, tree, host=Meddler(at=2, act=replace))
    assert reason(report) == "changed", "the tree was not kept for the expected reason"
    assert not renames, "no rename should have been attempted"
    assert (tree / "top").exists(), "something that had to survive is gone"
    assert (tmp_path / "elsewhere" / "top").exists(), (
        "something that had to survive is gone"
    )


def test_use_that_begins_after_inspection_stops_the_rename(
    tmp_path: Path,
) -> None:
    """Use that begins after inspection stops the rename."""
    tree = make_tree(tmp_path)
    host = Meddler(at=2, held={(tree / "top").stat().st_ino})
    assert reason(sweep(tmp_path, tree, host=host)) == "in-use", (
        "the tree was not kept for the expected reason"
    )
    assert host.scans == 3, "the tree must be refused without being renamed"
    assert (tree / "top").exists(), "something that had to survive is gone"


def test_restoring_never_replaces_a_new_directory(tmp_path: Path) -> None:
    """Restoring never replaces a new directory."""
    tree = make_tree(tmp_path)

    def retake() -> None:
        """Retake."""
        (moved,) = [p for p in tmp_path.iterdir() if p.name.startswith(".sweeping-")]
        (moved / "a" / "b" / "late").write_text("x")
        tree.mkdir()

    report = sweep(tmp_path, tree, host=Meddler(at=3, act=retake))
    ((_, why),) = report.kept
    assert "name taken" in why, "the sweep did not do what this case requires"
    assert listing(tree) == [], "the directory does not hold what it should"
    (moved,) = tmp_path.glob(".sweeping-*")
    assert (moved / "a" / "b" / "file").exists(), (
        "something that had to survive is gone"
    )


@pytest.mark.parametrize("change", ["new-file", "modified", "mount"])
def test_deletion_stops_at_anything_the_inspection_missed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    """Deletion stops at anything the inspection missed."""
    tree = make_tree(tmp_path)
    real_delete, real_mount = quarantine.delete, quarantine.mount_id
    inner = (tree / "a").stat().st_ino

    def meddle(parent: int, name: str, inventory: Inventory) -> None:
        """Meddle."""
        monkeypatch.setattr(quarantine, "delete", real_delete)
        moved = tmp_path / name
        match change:
            case "new-file":
                (moved / "a" / "b" / "late").write_text("x")
            case "modified":
                (moved / "a" / "b" / "file").write_text("new")
            case _:
                monkeypatch.setattr(
                    quarantine,
                    "mount_id",
                    lambda fd: real_mount(fd) + (os.fstat(fd).st_ino == inner),
                )
        real_delete(parent, name, inventory)

    monkeypatch.setattr("scratch_sweep.sweep.delete", meddle)
    report = sweep(tmp_path, tree)
    assert reason(report) == "changed-during-removal", (
        "the tree was not kept for the expected reason"
    )
    assert (tree / "a" / "b" / "file").exists(), "something that had to survive is gone"
    if change == "new-file":
        assert (tree / "a" / "b" / "late").read_text() == "x", "the arrival was lost"
    if change == "modified":
        assert (tree / "a" / "b" / "file").read_text() == "new", "the change was lost"
