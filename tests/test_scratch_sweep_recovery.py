"""A sweep killed at any step loses nothing and strands nothing."""

import collections.abc as cabc
import json
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from scratch_sweep_support import APP, DAY, Meddler, listing, make_tree, sweep

pytestmark = pytest.mark.usefixtures("aged_by_mtime")

# Each case kills the sweep around one call: "before" or "after" it runs.
STEPS = {
    "recorded": ("quarantine.Journal", "save", "after", 1),
    "renamed": ("judging", "rename_exclusive", "after", 1),
    "part-deleted": ("os", "unlink", "after", 1),
    "deleted": ("quarantine.Journal", "forget", "before", 1),
}
_KILLED = """
import os, signal, sys
sys.path.insert(0, {app!r})
from scratch_sweep import judging, quarantine, sweep, tree as walk
if {aged}:
    walk.last_changed = lambda status: status.st_mtime
target, name, when, count = {target}, {name!r}, {when!r}, {count}
real, calls = getattr(target, name), []
def killing(*args, **kwargs):
    calls.append(None)
    if len(calls) == count and when == "before":
        os.kill(os.getpid(), signal.SIGKILL)
    result = real(*args, **kwargs)
    if len(calls) == count and when == "after":
        os.kill(os.getpid(), signal.SIGKILL)
    return result
setattr(target, name, killing)
journal = quarantine.Journal(quarantine.Path({journal!r}))
sweep.Sweeper(journal).run([sweep.Candidate({tree!r}, {day})])
"""


def _kill_at(step: str, base: Path, tree: Path, idle: float = DAY) -> None:
    """Kill at."""
    target, name, when, count = STEPS[step]
    script = textwrap.dedent(_KILLED).format(
        app=str(APP),
        target=target,
        name=name,
        when=when,
        count=count,
        journal=str(base / "journal"),
        tree=str(tree),
        day=idle,
        # A test of the age rule itself passes its own, short, idle age.
        aged=idle == DAY,
    )
    result = subprocess.run([sys.executable, "-B", "-c", script], check=False)
    assert result.returncode == -signal.SIGKILL, (
        "the sweep was not killed at the chosen step"
    )


def _left(tmp_path: Path, tree: Path) -> Path | None:
    """Return where what is left of a killed sweep's tree now is."""
    return next(tmp_path.glob(".sweeping-*"), tree if tree.exists() else None)


@pytest.mark.parametrize("step", list(STEPS))
def test_what_a_kill_leaves_is_given_its_name_back(tmp_path: Path, step: str) -> None:
    """Recovery restores; it never carries on deleting."""
    tree = make_tree(tmp_path)
    _kill_at(step, tmp_path, tree)
    left = _left(tmp_path, tree)
    survivors = None if left is None else listing(left)
    sweep(tmp_path)
    assert (listing(tree) if tree.exists() else None) == survivors, listing(tmp_path)
    assert listing(tmp_path / "journal") == [], "the journal should be empty"


@pytest.mark.parametrize("make", [Path.mkdir, Path.touch], ids=["directory", "file"])
def test_what_appears_in_a_part_deleted_tree_survives(
    tmp_path: Path, make: cabc.Callable[[Path], None]
) -> None:
    """Something new in the remains is never removed by recovery."""
    tree = make_tree(tmp_path)
    _kill_at("part-deleted", tmp_path, tree)
    (moved,) = tmp_path.glob(".sweeping-*")
    make(moved / "late")
    survivors = listing(moved)
    sweep(tmp_path)
    assert listing(tree) == survivors, "the directory does not hold what it should"


def test_the_name_taken_after_a_partial_removal_keeps_both(tmp_path: Path) -> None:
    """The remains stay set aside rather than replace what took their name."""
    tree = make_tree(tmp_path)
    _kill_at("part-deleted", tmp_path, tree)
    (moved,) = tmp_path.glob(".sweeping-*")
    survivors = listing(moved)
    tree.mkdir()
    report = sweep(tmp_path)
    assert "both kept" in report.notes[0], "recovery did not report what it did"
    assert (listing(moved), listing(tree)) == (survivors, []), listing(tmp_path)


def test_a_record_with_fields_of_an_earlier_version_is_read(tmp_path: Path) -> None:
    """Fields no longer used do not make a record unreadable."""
    tree = make_tree(tmp_path)
    before = listing(tree)
    _kill_at("renamed", tmp_path, tree)
    (record,) = (tmp_path / "journal").glob("*.json")
    fields = json.loads(record.read_text())
    fields.update(idle_seconds=1.0, remove_git=False, deleting=True)
    record.write_text(json.dumps(fields))
    sweep(tmp_path)
    assert listing(tree) == before, "the tree was not restored"


def test_a_run_with_nothing_to_judge_still_counts_hidden_processes(
    tmp_path: Path,
) -> None:
    """The count in the report comes from a scan, even with no candidates."""
    host = Meddler()
    sweep(tmp_path, host=host)
    assert host.scans == 1, "no scan was taken"


def test_recovery_keeps_both_when_the_name_is_taken(tmp_path: Path) -> None:
    """Recovery keeps both when the name is taken."""
    tree = make_tree(tmp_path)
    _kill_at("renamed", tmp_path, tree)
    tree.mkdir()
    report = sweep(tmp_path)
    assert "both kept" in report.notes[0], "recovery did not report what it did"
    assert listing(tmp_path / "journal"), "expected the record to stay"
    (moved,) = tmp_path.glob(".sweeping-*")
    assert (moved / "a" / "b" / "file").exists(), (
        "something that had to survive is gone"
    )
    assert listing(tree) == [], "the directory does not hold what it should"


def test_a_dry_run_recovers_nothing(tmp_path: Path) -> None:
    """A dry run recovers nothing."""
    tree = make_tree(tmp_path)
    _kill_at("renamed", tmp_path, tree)
    before = listing(tmp_path)
    report = sweep(tmp_path, dry_run=True)
    assert "would recover" in report.notes[0], "recovery did not report what it did"
    assert listing(tmp_path) == before, "the directory does not hold what it should"


def test_something_else_under_a_quarantine_name_is_left_alone(tmp_path: Path) -> None:
    """Only the tree that was moved is given the old name."""
    tree = make_tree(tmp_path)
    _kill_at("renamed", tmp_path, tree)
    (moved,) = tmp_path.glob(".sweeping-*")
    moved.rename(tmp_path / "aside")
    moved.mkdir()
    report = sweep(tmp_path)
    assert "not the tree that was moved" in report.notes[0], report.notes
    assert (moved.is_dir(), tree.exists()) == (True, False), listing(tmp_path)
