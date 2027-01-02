"""Use and writes that arrive after a tree has been judged, and their limits."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from scratch_sweep import cli, judging
from scratch_sweep import sweep as sweep_module
from scratch_sweep.activity import Host
from scratch_sweep.judging import Policy
from scratch_sweep.quarantine import Journal
from scratch_sweep.sweep import Candidate, Sweeper
from scratch_sweep.tree import Inventory
from scratch_sweep_support import (
    DAY,
    age,
    fake_proc,
    holder,
    make_tree,
    reason,
    sweep,
)

pytestmark = pytest.mark.usefixtures("aged_by_mtime")

# Long enough for the coarse clock behind file times to move on.
TICK = 0.05


def test_the_old_path_is_gone_for_anyone_arriving_after_the_last_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tree is renamed before that scan, so its old name opens nothing."""
    tree = make_tree(tmp_path)
    real = sweep_module.delete
    seen: list[int] = []

    def open_first(parent: int, name: str, inventory: Inventory) -> None:
        """Have another process open the old path, then delete."""
        code = (
            "import sys\ntry: open(sys.argv[1])\nexcept FileNotFoundError: sys.exit(3)"
        )
        command = [sys.executable, "-c", code, str(tree / "top")]
        seen.append(subprocess.run(command, check=False).returncode)
        real(parent, name, inventory)

    monkeypatch.setattr(sweep_module, "delete", open_first)
    sweep(tmp_path, tree)
    assert seen == [3], "the old path could still be opened"


def test_a_directory_entered_just_before_the_rename_protects_its_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A handle older than the rename is there for the scan that follows it."""
    tree = make_tree(tmp_path)
    real = judging.rename_exclusive
    holders = []

    def enter_first(parent: int, source: str, target: str) -> None:
        """Start a process working in the tree, then rename it."""
        if not holders:
            # No path on its command line: only the handle can be seen.
            held = holder("", cwd=str(tree / "a"))
            held.__enter__()
            holders.append(held)
        real(parent, source, target)

    monkeypatch.setattr(judging, "rename_exclusive", enter_first)
    try:
        report = sweep(tmp_path, tree)
    finally:
        for held in holders:
            held.__exit__(None, None, None)
    assert reason(report) == "referenced", "a working directory was not seen"
    assert (tree / "a" / "b" / "file").exists(), "the tree was not given back"


def test_a_linked_file_rewritten_with_its_old_time_put_back_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The change time betrays the rewrite, also for a file with two names."""
    tree = make_tree(tmp_path)
    (tree / "a" / "link").hardlink_to(tree / "top")
    age(tree)
    real = sweep_module.delete

    def rewrite_first(parent: int, name: str, inventory: Inventory) -> None:
        """Rewrite the file after the last walk and restore its time."""
        file = tmp_path / name / "top"
        before = file.stat()
        time.sleep(TICK)
        file.write_text("new!")
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
        real(parent, name, inventory)

    monkeypatch.setattr(sweep_module, "delete", rewrite_first)
    assert reason(sweep(tmp_path, tree)) == "changed-during-removal", "not noticed"
    assert (tree / "top").read_text() == "new!", "the new contents were lost"


def test_a_file_written_after_its_directory_was_checked_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each file is checked again just before it is removed."""
    tree = tmp_path / "tree"
    tree.mkdir()
    for name in ("first", "second"):
        (tree / name).write_text("data")
    age(tree)
    real = os.unlink
    written: list[str] = []

    def write_the_other(name: str, *, dir_fd: int | None = None) -> None:
        """At the first removal, write the file not yet removed."""
        if not written and name in {"first", "second"}:
            other = ({"first", "second"} - {name}).pop()
            descriptor = os.open(other, os.O_WRONLY, dir_fd=dir_fd)
            os.write(descriptor, b"new!")
            os.close(descriptor)
            written.append(other)
        real(name, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", write_the_other)
    assert reason(sweep(tmp_path, tree)) == "changed-during-removal", "not noticed"
    assert (tree / written[0]).read_text() == "new!", "the new contents were lost"


def _process(proc: Path, pid: str = "4242") -> None:
    """Write one fake process holding nothing of interest."""
    entry = proc / pid
    (entry / "fd").mkdir(parents=True)
    for name in ("cwd", "root", "exe", "fd/0"):
        (entry / name).symlink_to("/")
    for name in ("maps", "cmdline", "environ"):
        (entry / name).write_text("")


@pytest.mark.parametrize(
    "part", ["cwd", "root", "exe", "0", "maps", "cmdline", "environ"]
)
@pytest.mark.parametrize(
    "error", [PermissionError, FileNotFoundError, ProcessLookupError]
)
def test_a_process_partly_refused_is_counted_and_one_that_left_is_not(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    part: str,
    error: type[OSError],
) -> None:
    """Any part that may not be read makes the process one not inspected."""
    proc = fake_proc(tmp_path)
    _process(proc)
    readlink, read_bytes = Path.readlink, Path.read_bytes

    def refuse(path: Path) -> None:
        """Fail for the chosen part of the fake process."""
        if path.name == part and "4242" in path.parts:
            raise error

    def link(path: Path) -> Path:
        """Read a link unless refused."""
        refuse(path)
        return readlink(path)

    def text(path: Path) -> bytes:
        """Read a file unless refused."""
        refuse(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "readlink", link)
    monkeypatch.setattr(Path, "read_bytes", text)
    found = Host(proc).snapshot(("/nonexistent",)).hidden_processes
    assert found == (error is PermissionError), f"{part}: {error.__name__}"


def test_a_process_refused_in_several_parts_counts_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The count is of processes, not of refusals."""
    proc = fake_proc(tmp_path)
    _process(proc)
    readlink = Path.readlink

    def link(path: Path) -> Path:
        """Refuse every link of the fake process."""
        if "4242" in path.parts:
            raise PermissionError
        return readlink(path)

    monkeypatch.setattr(Path, "readlink", link)
    found = Host(proc).snapshot(()).hidden_processes
    assert found == 1, "one process was counted more than once"


@pytest.mark.parametrize("denied", ["fd", "root", "exe", "maps", "environ"])
def test_what_of_a_process_can_be_read_still_protects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, denied: str
) -> None:
    """One refused part does not stop the rest of the process being read."""
    tree = make_tree(tmp_path)
    proc = fake_proc(tmp_path)
    _process(proc)
    (proc / "4242" / "cwd").unlink()
    (proc / "4242" / "cwd").symlink_to(tree / "a")
    readlink, read_bytes, iterdir = Path.readlink, Path.read_bytes, Path.iterdir

    def refuse(path: Path) -> None:
        """Fail for the chosen part of the fake process."""
        if path.name == denied and "4242" in path.parts:
            raise PermissionError

    def link(path: Path) -> Path:
        """Read a link unless refused."""
        refuse(path)
        return readlink(path)

    def text(path: Path) -> bytes:
        """Read a file unless refused."""
        refuse(path)
        return read_bytes(path)

    def listed(path: Path) -> object:
        """List a directory unless refused."""
        refuse(path)
        return iterdir(path)

    monkeypatch.setattr(Path, "readlink", link)
    monkeypatch.setattr(Path, "read_bytes", text)
    monkeypatch.setattr(Path, "iterdir", listed)
    found = Host(proc).snapshot(("/nonexistent",))
    assert found.hidden_processes == 1, "the refusal was not counted"
    assert found.names(str(tree)), "a readable handle was missed"


@pytest.mark.parametrize(("past", "removed"), [(-1.0, False), (1.0, True)])
def test_the_idle_age_is_judged_by_the_sweepers_clock(
    tmp_path: Path, past: float, removed: bool
) -> None:
    """A tree goes once the clock passes its newest time plus the age."""
    tree = make_tree(tmp_path)
    newest = max(p.stat().st_mtime for p in [tree, *tree.rglob("*")])
    policy = Policy(clock=lambda: newest + DAY + past)
    sweeper = Sweeper(Journal(tmp_path / "journal"), policy=policy)
    sweeper.run([Candidate(str(tree), DAY)])
    assert tree.exists() is not removed, "the clock was not the one judged by"


@pytest.mark.skipif(os.getuid() == 0, reason="root reads every directory")
def test_a_size_that_could_not_be_measured_whole_is_said_to_be_partial(
    tmp_path: Path,
) -> None:
    """A kept repository is never quietly reported as smaller than it is."""
    tree = make_tree(tmp_path)
    closed = tree / ".git" / "closed"
    closed.mkdir(parents=True)
    age(tree)
    closed.chmod(0)
    try:
        report = sweep(tmp_path, tree, dry_run=True)
    finally:
        closed.chmod(0o700)
    text = cli.render(report, dry_run=True, verbose=False)
    assert "at least" in text, text


def test_a_write_between_a_check_and_an_unlink_is_seen_at_the_next_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The renewed change time would hide it; the modification time does not."""
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "first").write_text("data")
    (tree / "second").hardlink_to(tree / "first")
    age(tree)
    real = os.unlink
    written: list[str] = []

    def write_then_unlink(name: str, *, dir_fd: int | None = None) -> None:
        """Write the file after its first name was checked."""
        if not written and name in {"first", "second"}:
            descriptor = os.open(name, os.O_WRONLY, dir_fd=dir_fd)
            os.write(descriptor, b"new!")
            os.close(descriptor)
            written.append(({"first", "second"} - {name}).pop())
        real(name, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", write_then_unlink)
    assert reason(sweep(tmp_path, tree)) == "changed-during-removal", "not noticed"
    assert (tree / written[0]).read_text() == "new!", "the new contents were lost"
