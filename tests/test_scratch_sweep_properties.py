"""Properties of deletion and recovery over generated trees.

Each example builds its tree in a directory of its own below pytest's
temporary directory.
"""

import itertools
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from scratch_sweep import sweep as sweep_module
from scratch_sweep import tree as tree_module
from scratch_sweep.tree import Inventory
from scratch_sweep_support import APP, Meddler, age, listing, sweep

# Names of directories and files are kept apart, so that any two entries can
# share a parent.
_ENTRIES = st.lists(
    st.tuples(
        st.lists(st.sampled_from(["d", "e"]), max_size=3),
        st.sampled_from(["f", "g", "h"]),
    ),
    min_size=1,
    max_size=6,
    unique_by=lambda entry: (tuple(entry[0]), entry[1]),
)
_TICK = 0.02


def _contents(path: Path) -> dict[str, str]:
    """Return what every file below a directory says."""
    return {
        str(file.relative_to(path)): file.read_text()
        for file in sorted(path.rglob("*"))
        if file.is_file() and not file.is_symlink()
    }


def _build(base: Path, entries: list[tuple[list[str], str]]) -> Path:
    """Return an idle tree holding the entries and a link leading out of it."""
    tree = base / "tree"
    for directories, name in entries:
        parent = tree.joinpath(*directories)
        parent.mkdir(parents=True, exist_ok=True)
        (parent / name).write_text(name)
    (base / "outside").mkdir()
    (base / "outside" / "kept").write_text("outside")
    (tree / "link").symlink_to(base / "outside")
    age(tree)
    return tree


@settings(max_examples=30, deadline=None)
@given(
    entries=_ENTRIES,
    which=st.integers(min_value=0),
    scenario=st.tuples(
        st.sampled_from(["rewrite", "add-file", "add-directory"]),
        st.sampled_from(["before-rename", "after-rename", "before-delete"]),
    ),
)
def test_a_tree_with_one_changed_entry_is_never_wholly_removed(
    tmp_path_factory: pytest.TempPathFactory,
    entries: list[tuple[list[str], str]],
    which: int,
    scenario: tuple[str, str],
) -> None:
    """Whenever a change arrives, it survives and nothing outside changes."""
    change, when = scenario
    base = tmp_path_factory.mktemp("changed")
    tree = _build(base, entries)
    directories, name = entries[which % len(entries)]
    relative = Path(*directories, name)
    made: list[Path] = []

    def alter() -> None:
        """Change one entry wherever the tree now is."""
        moved = next(base.glob(".sweeping-*"), tree)
        target = moved / relative
        time.sleep(_TICK)
        match change:
            case "rewrite":
                target.write_text("changed")
            case "add-file":
                target = target.with_name("new")
                target.write_text("changed")
            case _:
                target = target.with_name("new")
                target.mkdir()
        made.append(target.relative_to(moved))

    real = sweep_module.delete

    def alter_then_delete(parent: int, name: str, inventory: Inventory) -> None:
        """Change the entry after the last walk."""
        alter()
        real(parent, name, inventory)

    host = Meddler()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tree_module, "last_changed", lambda s: s.st_mtime)
        if when == "before-delete":
            patch.setattr(sweep_module, "delete", alter_then_delete)
        else:
            # Scan 2 precedes the renames and scan 3 follows them.
            host = Meddler(at=2 if when == "before-rename" else 3, act=alter)
        sweep(base, tree, host=host)

    (survivor,) = made
    assert (tree / survivor).exists(), listing(base)
    if change != "add-directory":
        assert (tree / survivor).read_text() == "changed", "the change was lost"
    assert _contents(base / "outside") == {"kept": "outside"}, listing(base)


_KILL_AT = """
import itertools, os, signal, sys
sys.path.insert(0, {app!r})
from scratch_sweep import judging, quarantine, sweep, tree as walk
walk.last_changed = lambda status: status.st_mtime
calls = itertools.count(1)
def killing(real):
    def call(*args, **kwargs):
        if next(calls) == {point}:
            os.kill(os.getpid(), signal.SIGKILL)
        return real(*args, **kwargs)
    return call
for target, name in [
    (quarantine.Journal, "save"), (judging, "rename_exclusive"),
    (os, "unlink"), (os, "rmdir"), (quarantine.Journal, "forget"),
]:
    setattr(target, name, killing(getattr(target, name)))
journal = quarantine.Journal(quarantine.Path({journal!r}))
sweep.Sweeper(journal).run([sweep.Candidate({tree!r}, 86400)])
"""


@settings(max_examples=20, deadline=None)
@given(entries=_ENTRIES, point=st.integers(min_value=1, max_value=14))
def test_recovery_gives_back_what_any_interruption_left_and_deletes_nothing(
    tmp_path_factory: pytest.TempPathFactory,
    entries: list[tuple[list[str], str]],
    point: int,
) -> None:
    """The result is the original name holding the remains, or a finished tree."""
    base = tmp_path_factory.mktemp("killed")
    tree = _build(base, entries)
    original = set(listing(tree))
    script = textwrap.dedent(_KILL_AT).format(
        app=str(APP), point=point, journal=str(base / "journal"), tree=str(tree)
    )
    result = subprocess.run([sys.executable, "-B", "-c", script], check=False)
    assert result.returncode in {0, -signal.SIGKILL}, result.returncode
    left = next(base.glob(".sweeping-*"), tree if tree.exists() else None)
    remains = None if left is None else listing(left)

    sweep(base)

    after = listing(tree) if tree.exists() else None
    assert after == remains, listing(base)
    assert remains is None or set(remains) <= original, remains
    assert not list(base.glob(".sweeping-*")), listing(base)
    assert not list(itertools.chain((base / "journal").glob("*.json"))), "a record"
    assert _contents(base / "outside") == {"kept": "outside"}, listing(base)
