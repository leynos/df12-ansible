"""Changes that arrive after a tree was judged, and parts that cannot be read.

The change-time tests use the real rule and a later clock.
"""

import dataclasses as dc
import errno
import os
import stat
import time
from pathlib import Path

import pytest
from scratch_sweep import directory
from scratch_sweep.activity import Host, ProbeError
from scratch_sweep.judging import Policy, moved_aside
from scratch_sweep.quarantine import Journal, Record
from scratch_sweep.sweep import Candidate, Report, Sweeper
from scratch_sweep_support import DAY, Meddler, fake_proc, listing, make_tree, reason

_TICK = 0.05


def _sweep_with(tmp_path: Path, tree: Path, host: Meddler, clock: float) -> Report:
    """Sweep one tree as if the time were ``clock``."""
    journal = Journal(tmp_path / "journal")
    sweeper = Sweeper(journal, host, policy=Policy(clock=lambda: clock))
    return sweeper.run([Candidate(str(tree), DAY)])


@pytest.mark.usefixtures("aged_by_mtime")
@pytest.mark.parametrize("change", ["chmod", "utime", "chown"])
def test_a_change_to_the_top_after_judging_keeps_the_tree(
    tmp_path: Path, change: str
) -> None:
    """The second walk cannot see it: the rename moved the top's change time."""
    tree = make_tree(tmp_path)
    before = listing(tree)

    def alter() -> None:
        """Change the candidate's own metadata, and nothing else."""
        time.sleep(_TICK)
        status = tree.stat()
        match change:
            case "chmod":
                tree.chmod(0o700)
            case "utime":
                os.utime(tree, ns=(status.st_atime_ns, status.st_mtime_ns))
            case _:
                os.chown(tree, status.st_uid, status.st_gid)

    report = _sweep_with(tmp_path, tree, Meddler(at=2, act=alter), time.time())

    assert reason(report) == "changed", report.kept
    assert listing(tree) == before, "the tree was not kept under its own name"
    assert not list(tmp_path.glob(".sweeping-*")), "a tree was set aside"
    assert not list((tmp_path / "journal").glob("*.json")), "a record was left"


def test_a_change_to_a_directory_below_the_top_is_seen_as_recent(
    tmp_path: Path,
) -> None:
    """The second walk reads its change time."""
    tree = make_tree(tmp_path)
    made = time.time()

    def alter() -> None:
        """Change a directory's mode once it is newer than the limit."""
        time.sleep(1.0)
        (tree / "a").chmod(0o700)

    host = Meddler(at=2, act=alter)
    report = _sweep_with(tmp_path, tree, host, made + DAY + 0.5)

    assert reason(report) == "recent", report.kept
    assert tree.is_dir(), "the tree was not given its name back"


_EXITED = [errno.ENOENT, errno.ESRCH]
_UNREADABLE = [errno.EIO, errno.EMFILE, errno.ENOMEM, errno.EACCES]
_PARTS = [
    ("read_bytes", "cmdline"),
    ("read_bytes", "environ"),
    ("read_bytes", "maps"),
    ("readlink", "cwd"),
    ("stat", "cwd"),
    ("iterdir", "fd"),
]


def _process(base: Path) -> tuple[Path, Path]:
    """Write a process filesystem with one process holding one directory."""
    held = base / "held"
    held.mkdir()
    proc = fake_proc(base)
    entry = proc / "1234"
    (entry / "fd").mkdir(parents=True)
    (entry / "cmdline").write_bytes(b"tool\0/watched/named\0")
    (entry / "environ").write_bytes(b"A=1\0")
    (entry / "maps").write_text("")
    for link in ("cwd", "root", "exe"):
        (entry / link).symlink_to(held)
    return proc, held


def _injected(
    patch: pytest.MonkeyPatch, operation: str, part: str, number: int
) -> None:
    """Make one operation on one part of the process fail."""
    owner = os if operation == "stat" else Path
    real = getattr(owner, operation)

    def failing(path: object, *args: object, **kwargs: object) -> object:
        """Fail for the chosen part only."""
        if str(path).endswith(f"1234/{part}"):
            raise OSError(number, os.strerror(number))
        return real(path, *args, **kwargs)

    patch.setattr(owner, operation, failing)


@pytest.mark.parametrize("number", _EXITED + _UNREADABLE, ids=errno.errorcode.get)
@pytest.mark.parametrize("fails", _PARTS, ids="-".join)
def test_only_a_vanished_process_is_not_counted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fails: tuple[str, str],
    number: int,
) -> None:
    """Any other failure counts the process as hidden and reads the rest."""
    operation, part = fails
    proc, held = _process(tmp_path)
    _injected(monkeypatch, operation, part, number)

    found = Host(proc).snapshot(("/watched",))

    assert found.hidden_processes == (number in _UNREADABLE), found
    if number in _UNREADABLE:
        assert stat.S_ISDIR(held.stat().st_mode), "the fixture is wrong"
        assert str(held) in found.paths, "the other links were not read"
        if part != "cmdline":
            assert "/watched/named" in found.paths, "the command line was not read"


@pytest.mark.parametrize("number", _EXITED + _UNREADABLE, ids=errno.errorcode.get)
def test_a_process_list_that_cannot_be_read_fails_the_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    """An empty host must never be reported for one that could not be read."""
    proc, _ = _process(tmp_path)

    def failing(path: Path) -> object:
        """Refuse to list the process filesystem."""
        raise OSError(number, os.strerror(number), str(path))

    monkeypatch.setattr(Path, "iterdir", failing)
    with pytest.raises(ProbeError):
        Host(proc).snapshot(())


@pytest.mark.parametrize("other", ["device", "inode"])
def test_only_the_directory_that_was_inspected_is_renamed(
    tmp_path: Path, other: str
) -> None:
    """The identity counts even where the change time agrees."""
    tree = make_tree(tmp_path)
    status = tree.stat()
    record = Record.new(str(tree), (status.st_dev, status.st_ino))
    record = dc.replace(record, **{other: getattr(record, other) + 1})
    with directory.held(str(tmp_path)) as parent:
        moved = moved_aside(parent, record, status.st_ctime_ns)
    assert not moved, "something else was renamed"
    assert tree.is_dir(), "the tree lost its name"
