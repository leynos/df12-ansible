"""Changes made while a sweep is under way."""

import os
from pathlib import Path

import pytest
from scratch_sweep import quarantine
from scratch_sweep.tree import Inventory
from scratch_sweep_support import Meddler, age, listing, make_tree, reason, sweep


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
        "expected reason(report) in ('recent', 'changed')"
    )
    assert listing(tree) == ["a", "a/b", "a/b/file", "a/b/late", "top"], (
        "expected listing(tree) == ['a', 'a/b', 'a/b/file', 'a/b/late', 'to"
    )
    assert [p.name.startswith(".sweeping-") for p in moved] == [scan == 3], (
        "expected [p.name.startswith('.sweeping-') for p in moved] == [scan"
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
    assert reason(report) == "changed", "expected reason(report) == 'changed'"
    assert (tree / "a" / "arrival").exists(), (
        "expected (tree / 'a' / 'arrival').exists()"
    )
    assert (tree / "top").exists(), "expected (tree / 'top').exists()"


def test_a_replaced_candidate_is_never_renamed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A replaced candidate is never renamed."""
    tree = make_tree(tmp_path)
    renames: list[object] = []
    monkeypatch.setattr(
        "scratch_sweep.sweep.rename_exclusive", lambda *a: renames.append(a)
    )

    def replace() -> None:
        """Replace."""
        tree.rename(tmp_path / "elsewhere")
        make_tree(tmp_path)

    report = sweep(tmp_path, tree, host=Meddler(at=2, act=replace))
    assert reason(report) == "changed", "expected reason(report) == 'changed'"
    assert not renames, "expected not renames"
    assert (tree / "top").exists(), "expected (tree / 'top').exists()"
    assert (tmp_path / "elsewhere" / "top").exists(), (
        "expected (tmp_path / 'elsewhere' / 'top').exists()"
    )


def test_use_that_begins_after_inspection_stops_the_rename(
    tmp_path: Path,
) -> None:
    """Use that begins after inspection stops the rename."""
    tree = make_tree(tmp_path)
    host = Meddler(at=2, held={(tree / "top").stat().st_ino})
    assert reason(sweep(tmp_path, tree, host=host)) == "in-use", (
        "expected reason(sweep(tmp_path, tree, host=host)) == 'in-use'"
    )
    assert host.scans == 3, "the tree must be refused without being renamed"
    assert (tree / "top").exists(), "expected (tree / 'top').exists()"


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
    assert "name taken" in why, "expected 'name taken' in why"
    assert listing(tree) == [], "expected listing(tree) == []"
    (moved,) = tmp_path.glob(".sweeping-*")
    assert (moved / "a" / "b" / "file").exists(), (
        "expected (moved / 'a' / 'b' / 'file').exists()"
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
        "expected reason(report) == 'changed-during-removal'"
    )
    assert (tree / "a" / "b" / "file").exists(), (
        "expected (tree / 'a' / 'b' / 'file').exists()"
    )
