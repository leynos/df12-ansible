"""Fresh files with old dates, bare repositories, and runs that fail part way."""

import os
import time
from pathlib import Path

import pytest
from scratch_sweep import cli, judging, recovery
from scratch_sweep import sweep as sweep_module
from scratch_sweep import tree as tree_module
from scratch_sweep.activity import ProbeError, Snapshot
from scratch_sweep.quarantine import Journal, Record
from scratch_sweep.sweep import Candidate, Sweeper
from scratch_sweep.tree import Inventory, Rules
from scratch_sweep_support import (
    DAY,
    Meddler,
    age,
    holder,
    listing,
    make_tree,
    reason,
    sweep,
)
from test_scratch_sweep_recovery import _kill_at

# Longer than a scan of the process table takes.
SHORT = 1.5


def _roots(base: Path) -> tuple[Path, Path]:
    """Return two idle trees in two different directories."""
    for name in ("one", "two"):
        (base / name).mkdir()
    return make_tree(base / "one"), make_tree(base / "two")


def test_a_new_tree_with_old_modification_times_is_kept(tmp_path: Path) -> None:
    """An unpacked archive keeps its dates; its change times are new."""
    tree = make_tree(tmp_path)
    assert reason(sweep(tmp_path, tree)) == "recent", "a fresh tree was taken"


def test_the_rename_does_not_make_an_idle_tree_recent(tmp_path: Path) -> None:
    """Setting a tree aside changes its own change time, which is ignored."""
    tree = make_tree(tmp_path)
    time.sleep(2 * SHORT)
    report = Sweeper(Journal(tmp_path / "journal")).run([Candidate(str(tree), SHORT)])
    assert not tree.exists(), report.kept


def test_the_remains_of_a_killed_removal_wait_a_full_idle_period(
    tmp_path: Path,
) -> None:
    """What is restored is judged again from scratch."""
    tree = make_tree(tmp_path)
    time.sleep(2 * SHORT)
    _kill_at("part-deleted", tmp_path, tree, idle=SHORT)
    sweeper = Sweeper(Journal(tmp_path / "journal"))
    report = sweeper.run([Candidate(str(tree), SHORT)])
    assert tree.is_dir(), report.notes
    sweep(tmp_path)
    (why,) = [
        why
        for _, why in Sweeper(Journal(tmp_path / "journal"))
        .run([Candidate(str(tree), SHORT)])
        .kept
    ]
    assert why == "recent", why
    time.sleep(2 * SHORT)
    Sweeper(Journal(tmp_path / "journal")).run([Candidate(str(tree), SHORT)])
    assert not tree.exists(), "the remains were never removed"


def test_old_modification_times_do_not_make_a_new_tree_idle(tmp_path: Path) -> None:
    """The real change time counts: an unpacked tree has old dates only."""
    tree = make_tree(tmp_path)
    assert (tree / "top").stat().st_mtime < time.time() - DAY, "the fixture is wrong"
    assert reason(sweep(tmp_path, tree)) == "recent", "only mtime was looked at"


@pytest.mark.usefixtures("aged_by_mtime")
@pytest.mark.parametrize("where", [".", "a", "a/b/proj.git"])
def test_a_bare_repository_is_kept_like_any_other(tmp_path: Path, where: str) -> None:
    """HEAD, objects and refs together are a repository, whatever its name."""
    tree = make_tree(tmp_path)
    repository = tree / where
    for name in ("objects", "refs"):
        (repository / name).mkdir(parents=True, exist_ok=True)
    (repository / "HEAD").write_text("ref: refs/heads/main\n")
    age(tree)
    assert reason(sweep(tmp_path, tree)) == "git", "a bare repository was taken"
    Sweeper(Journal(tmp_path / "journal")).run([
        Candidate(str(tree), DAY, remove_git=True)
    ])
    assert not tree.exists(), "the option did not release it"


@pytest.mark.usefixtures("aged_by_mtime")
def test_two_of_the_three_names_are_not_a_repository(tmp_path: Path) -> None:
    """A directory of objects and a HEAD file alone protects nothing."""
    tree = make_tree(tmp_path)
    (tree / "objects").mkdir()
    (tree / "HEAD").write_text("x")
    age(tree)
    sweep(tmp_path, tree)
    assert not tree.exists(), "an ordinary tree was kept"


@pytest.mark.usefixtures("aged_by_mtime")
def test_the_report_says_how_much_the_git_rule_holds_back(tmp_path: Path) -> None:
    """Kept repositories are counted and measured."""
    tree = make_tree(tmp_path)
    (tree / ".git").mkdir()
    (tree / ".git" / "pack").write_bytes(b"x" * 100_000)
    age(tree)
    report = sweep(tmp_path, tree, dry_run=True)
    ((path, size),) = report.git
    assert (path, size >= 100_000) == (str(tree), True), size
    text = cli.render(report, dry_run=True, verbose=True)
    assert f"kept as git: 1 directories, about {size} bytes" in text, text
    assert f"kept: {tree} (git, {size} bytes)" in text, text


@pytest.mark.usefixtures("aged_by_mtime")
def test_a_scan_that_fails_after_the_renames_restores_every_tree(
    tmp_path: Path,
) -> None:
    """Nothing stays under a quarantine name when a batch is abandoned."""
    trees = [make_tree(tmp_path, name) for name in ("one", "two")]

    def fail() -> None:
        """Fail as an unreadable process table would."""
        raise ProbeError

    with pytest.raises(ProbeError):
        sweep(tmp_path, *trees, host=Meddler(at=3, act=fail))
    assert all(tree.is_dir() for tree in trees), listing(tmp_path)
    assert listing(tmp_path / "journal") == [], "the journal should be empty"


@pytest.mark.usefixtures("aged_by_mtime")
def test_a_parent_that_turns_into_a_link_keeps_only_its_own_tree(
    tmp_path: Path,
) -> None:
    """One unreachable directory does not stop the rest of the batch."""
    first, second = _roots(tmp_path)

    def relink() -> None:
        """Swap the first parent for a link to itself."""
        first.parent.rename(tmp_path / "moved")
        first.parent.symlink_to(tmp_path / "moved")

    report = sweep(tmp_path, first, second, host=Meddler(at=3, act=relink))
    assert not second.exists(), "the other tree was not removed"
    ((path, why),) = report.kept
    assert (path, why.split(";")[0]) == (str(first), "linked-parent"), why
    assert list((tmp_path / "moved").glob(".sweeping-*")), "the tree was lost"


@pytest.mark.usefixtures("aged_by_mtime")
def test_a_restore_that_fails_keeps_only_its_own_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error giving one tree its name back does not stop the others."""
    first, second = _roots(tmp_path)

    def refuse(*_args: object) -> bool:
        """Fail as a full or read-only filesystem would."""
        raise PermissionError(13, "refused")

    monkeypatch.setattr(sweep_module, "restore", refuse)

    def write_late() -> None:
        """Change the first tree, so that it must be given its name back."""
        (next(first.parent.glob(".sweeping-*")) / "late").write_text("x")

    late = Meddler(at=3, act=write_late)
    report = sweep(tmp_path, first, second, host=late)
    assert not second.exists(), "the other tree was not removed"
    assert [path for path, _ in report.kept] == [str(first)], report.kept


@pytest.mark.usefixtures("aged_by_mtime")
def test_an_error_judging_one_tree_keeps_only_that_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tree that cannot be walked is reported, and the run goes on."""
    first, second = _roots(tmp_path)
    real = tree_module.inspect

    def broken(parent: int, path: str, rules: Rules, activity: Snapshot) -> Inventory:
        """Fail for the first tree."""
        if path.startswith(f"{first.parent}/"):
            raise OSError(5, "input/output error")
        return real(parent, path, rules, activity)

    monkeypatch.setattr(judging, "inspect", broken)
    report = sweep(tmp_path, first, second)
    assert not second.exists(), "the other tree was not removed"
    assert [path for path, _ in report.kept] == [str(first)], report.kept


@pytest.mark.usefixtures("aged_by_mtime")
def test_an_error_recovering_one_tree_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each record is recovered on its own."""
    first, second = _roots(tmp_path)
    journal = Journal(tmp_path / "journal")
    for tree in (first, second):
        # As a run killed after renaming both would leave them.
        status = tree.stat()
        record = Record.new(str(tree), (status.st_dev, status.st_ino))
        journal.save(record)
        tree.rename(tree.with_name(record.moved))
    real = recovery.restore

    def once(parent: int, record: Record, journal: Journal) -> bool:
        """Fail for the tree of the first directory."""
        if record.parent == str(first.parent):
            raise OSError(5, "input/output error")
        return real(parent, record, journal)

    monkeypatch.setattr(recovery, "restore", once)
    report = sweep(tmp_path)
    assert len(report.notes) == 2, report.notes
    assert list(second.parent.glob("*")) == [second], "the second was not restored"


@pytest.mark.usefixtures("aged_by_mtime")
def test_a_rewrite_that_keeps_the_old_date_stops_the_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The change time shows what a restored modification time hides."""
    tree = make_tree(tmp_path)
    real = sweep_module.delete

    def rewrite_first(parent: int, name: str, inventory: Inventory) -> None:
        """Rewrite a file after the last walk, keeping its date."""
        target = tmp_path / name / "top"
        before = target.stat()
        time.sleep(0.05)
        target.write_text("new!")
        os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
        real(parent, name, inventory)

    monkeypatch.setattr(sweep_module, "delete", rewrite_first)
    assert reason(sweep(tmp_path, tree)) == "changed-during-removal", "not noticed"
    assert (tree / "top").read_text() == "new!", "the new contents were lost"


@pytest.mark.usefixtures("aged_by_mtime")
def test_hard_links_within_a_tree_do_not_stop_its_removal(tmp_path: Path) -> None:
    """Unlinking one name moves the change time of the others."""
    tree = make_tree(tmp_path)
    # In two sibling directories: whichever is emptied first changes the other
    # name before it is looked at.
    for name in ("left", "right"):
        (tree / name).mkdir()
    (tree / "left" / "name").hardlink_to(tree / "top")
    (tree / "right" / "name").hardlink_to(tree / "top")
    (tree / "top").unlink()
    age(tree)
    time.sleep(0.05)
    report = sweep(tmp_path, tree)
    assert not tree.exists(), report.kept


@pytest.mark.usefixtures("aged_by_mtime")
def test_a_process_naming_a_tree_below_two_watched_directories_keeps_it(
    tmp_path: Path,
) -> None:
    """The inner of two watched directories must not be read as a candidate."""
    (tmp_path / "root" / "nested").mkdir(parents=True)
    outer = make_tree(tmp_path / "root")
    inner = make_tree(tmp_path / "root" / "nested")
    with holder("", str(inner)):
        report = sweep(tmp_path, outer, inner)
    assert inner.exists(), "a tree named on a command line was taken"
    assert [path for path, _ in report.removed] == [str(outer)], report.kept


def test_reading_does_not_make_an_entry_recent(tmp_path: Path) -> None:
    """A fresh access time alone is no change."""
    file = tmp_path / "file"
    file.write_text("x")
    later = time.time() + DAY
    os.utime(file, (later, 0))
    assert tree_module.last_changed(file.stat()) < later, "the access time counted"


@pytest.mark.usefixtures("aged_by_mtime")
def test_a_linked_file_written_after_the_last_walk_stops_the_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file with two names is still compared by its modification time."""
    tree = make_tree(tmp_path)
    (tree / "a" / "link").hardlink_to(tree / "top")
    age(tree)
    real = sweep_module.delete

    def write_first(parent: int, name: str, inventory: Inventory) -> None:
        """Write the file after the last walk."""
        (tmp_path / name / "top").write_text("new!")
        real(parent, name, inventory)

    monkeypatch.setattr(sweep_module, "delete", write_first)
    assert reason(sweep(tmp_path, tree)) == "changed-during-removal", "not noticed"
    assert (tree / "top").read_text() == "new!", "the new contents were lost"
