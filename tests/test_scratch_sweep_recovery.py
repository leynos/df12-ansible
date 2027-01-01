"""A sweep killed at any step loses nothing and strands nothing."""

import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from scratch_sweep_support import APP, DAY, listing, make_tree, sweep

pytestmark = pytest.mark.usefixtures("aged_by_mtime")

# Each case kills the sweep around one call: "before" or "after" it runs.
STEPS = {
    "recorded": ("quarantine.Journal", "save", "after", 1),
    "renamed": ("judging", "rename_exclusive", "after", 1),
    "marked-deleting": ("quarantine.Journal", "save", "after", 2),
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


@pytest.mark.parametrize("step", ["recorded", "renamed"])
def test_a_tree_moved_but_not_deleted_is_restored(tmp_path: Path, step: str) -> None:
    """A tree moved but not deleted is restored."""
    tree = make_tree(tmp_path)
    before = listing(tree)
    _kill_at(step, tmp_path, tree)
    sweep(tmp_path)
    assert listing(tree) == before, "the directory does not hold what it should"
    assert listing(tmp_path / "journal") == [], "the journal should be empty"


@pytest.mark.parametrize("step", ["marked-deleting", "part-deleted", "deleted"])
def test_a_removal_that_had_begun_is_finished(tmp_path: Path, step: str) -> None:
    """A removal that had begun is finished."""
    tree = make_tree(tmp_path)
    _kill_at(step, tmp_path, tree)
    sweep(tmp_path)
    assert listing(tmp_path) == ["journal"], "the journal should be empty"


def test_an_interrupted_removal_of_a_tree_in_use_again_is_restored(
    tmp_path: Path,
) -> None:
    """An interrupted removal of a tree in use again is restored."""
    tree = make_tree(tmp_path)
    _kill_at("part-deleted", tmp_path, tree)
    (moved,) = tmp_path.glob(".sweeping-*")
    (moved / "late").write_text("x")
    survivors = listing(moved)
    sweep(tmp_path)
    assert listing(tree) == survivors, "the directory does not hold what it should"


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
