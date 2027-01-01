"""Everything that keeps an otherwise idle tree."""

import os
import socket
import types
from pathlib import Path

import pytest
from scratch_sweep import cli
from scratch_sweep import tree as tree_module
from scratch_sweep.activity import Host, ProbeError
from scratch_sweep_support import (
    age,
    fake_proc,
    holder,
    listing,
    make_tree,
    reason,
    sweep,
)

pytestmark = pytest.mark.usefixtures("aged_by_mtime")


@pytest.mark.parametrize(
    ("code", "options"),
    [
        ("", {"cwd": "{tree}/a"}),
        ("import sys; f = open(sys.argv[1])", {}),
        (
            (
                "import mmap, os, sys\n"
                "fd = os.open(sys.argv[1], os.O_RDONLY)\n"
                "m = mmap.mmap(fd, 0, prot=mmap.PROT_READ); os.close(fd)"
            ),
            {},
        ),
        (
            "import fcntl, sys; f = open(sys.argv[1])\nfcntl.flock(f, fcntl.LOCK_SH)",
            {},
        ),
    ],
    ids=["cwd", "open-file", "mapping", "flock"],
)
def test_a_tree_a_process_is_using_is_kept(
    tmp_path: Path, code: str, options: dict[str, str]
) -> None:
    """A tree a process is using is kept."""
    tree = make_tree(tmp_path)
    cwd = options["cwd"].format(tree=tree) if "cwd" in options else None
    argument = str(tree / "a" / "b" / "file") if not options else "-"
    before = listing(tree)
    with holder(code, argument, cwd=cwd):
        assert reason(sweep(tmp_path, tree)) in {"in-use", "referenced"}, (
            "the tree was not kept for the expected reason"
        )
    assert listing(tree) == before, "the directory does not hold what it should"


def test_a_file_open_under_a_name_outside_the_tree_keeps_it(tmp_path: Path) -> None:
    """A file open under a name outside the tree keeps it."""
    tree = make_tree(tmp_path)
    outside = tmp_path / "outside"
    outside.hardlink_to(tree / "a" / "b" / "file")
    with holder("import sys; f = open(sys.argv[1])", str(outside)):
        assert reason(sweep(tmp_path, tree, dry_run=True)) == "in-use", (
            "the tree was not kept for the expected reason"
        )
        assert reason(sweep(tmp_path, tree)) == "in-use", (
            "the tree was not kept for the expected reason"
        )
    assert (tree / "a" / "b" / "file").exists(), "something that had to survive is gone"


@pytest.mark.parametrize("channel", ["cmdline", "environ"])
def test_a_tree_only_named_by_a_process_is_kept_and_nothing_is_echoed(
    tmp_path: Path, channel: str
) -> None:
    """A tree only named by a process is kept and nothing is echoed."""
    tree = make_tree(tmp_path)
    secret = "s3cret-value"  # ruff: ignore[hardcoded-password-string] - a marker, not a credential
    args = [f"--basetemp={tree}/a", secret] if channel == "cmdline" else []
    env = os.environ | {"TOKEN": secret}
    if channel == "environ":
        env["SOMEDIR"] = f"/nowhere:{tree}"
    with holder("", *args, env=env):
        report = sweep(tmp_path, tree, dry_run=True)
        assert reason(sweep(tmp_path, tree)) == "referenced", (
            "the tree was not kept for the expected reason"
        )
    assert reason(report) == "referenced", (
        "the tree was not kept for the expected reason"
    )
    shown = repr(report) + cli.render(report, dry_run=False, verbose=True)
    assert secret not in shown, "text from a process's environment or arguments leaked"


@pytest.mark.parametrize(
    ("table", "expected"),
    [("locks", "in-use"), ("mounts", "mount")],
)
def test_the_lock_and_mount_tables_are_honoured(
    tmp_path: Path, table: str, expected: str
) -> None:
    """The lock and mount tables are honoured."""
    tree = make_tree(tmp_path)
    inode = (tree / "a" / "b" / "file").stat().st_ino
    proc = fake_proc(
        tmp_path,
        locks=f"1: POSIX ADVISORY WRITE 9 08:01:{inode} 0 EOF\n"
        if table == "locks"
        else "",
        mounts=f"{tree}/a/b" if table == "mounts" else "",
    )
    assert reason(sweep(tmp_path, tree, host=Host(proc))) == expected, (
        "the tree was not kept for the expected reason"
    )
    assert (tree / "a" / "b" / "file").exists(), "something that had to survive is gone"


def test_an_unreadable_mount_table_removes_nothing(tmp_path: Path) -> None:
    """An unreadable mount table removes nothing."""
    tree = make_tree(tmp_path)
    with pytest.raises(ProbeError):
        sweep(tmp_path, tree, host=Host(tmp_path / "no-proc"))
    assert tree.exists(), "something that had to survive is gone"


def test_a_directory_on_another_mount_keeps_the_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A directory on another mount keeps the tree."""
    tree = make_tree(tmp_path)
    inner = (tree / "a" / "b").stat().st_ino
    real = tree_module.mount_id
    monkeypatch.setattr(
        tree_module,
        "mount_id",
        lambda fd: real(fd) + (os.fstat(fd).st_ino == inner),
    )
    assert reason(sweep(tmp_path, tree)) == "mount", (
        "the tree was not kept for the expected reason"
    )
    assert (tree / "a" / "b" / "file").exists(), "something that had to survive is gone"


def test_an_entry_of_another_owner_keeps_the_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An entry of another owner keeps the tree."""
    tree = make_tree(tmp_path)
    real = os.stat

    def theirs(
        path: str, *, dir_fd: int | None = None, follow_symlinks: bool = True
    ) -> object:
        """Theirs."""
        status = real(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)
        if path != "file":
            return status
        fields = {n: getattr(status, n) for n in dir(status) if n.startswith("st_")}
        return types.SimpleNamespace(**fields | {"st_uid": status.st_uid + 1})

    monkeypatch.setattr(os, "stat", theirs)
    report = sweep(tmp_path, tree)
    monkeypatch.undo()
    assert reason(report) == "foreign-owner", (
        "the tree was not kept for the expected reason"
    )
    assert (tree / "top").exists(), "something that had to survive is gone"


@pytest.mark.parametrize("kind", ["fifo", "socket"])
def test_a_special_file_keeps_the_tree(tmp_path: Path, kind: str) -> None:
    """A special file keeps the tree."""
    tree = make_tree(tmp_path, "t")
    special = tree / "s"
    if kind == "fifo":
        os.mkfifo(special)
    else:
        with socket.socket(socket.AF_UNIX) as server:
            descriptor = os.open(tree, os.O_PATH)
            server.bind(f"/proc/self/fd/{descriptor}/s")
            os.close(descriptor)
    age(tree)
    assert reason(sweep(tmp_path, tree)) == "special-file", (
        "the tree was not kept for the expected reason"
    )
    assert (tree / "top").exists(), "something that had to survive is gone"


@pytest.mark.skipif(os.getuid() == 0, reason="root reads everything")
@pytest.mark.parametrize("mode", [0o000, 0o400], ids=["unlistable", "unsearchable"])
def test_an_unreadable_directory_keeps_the_whole_tree(
    tmp_path: Path, mode: int
) -> None:
    """An unreadable directory keeps the whole tree."""
    tree = make_tree(tmp_path)
    closed = tree / "a" / "b"
    closed.chmod(mode)
    try:
        assert reason(sweep(tmp_path, tree)) == "unreadable", (
            "the tree was not kept for the expected reason"
        )
        assert closed.stat().st_mode & 0o777 == mode, (
            "the sweep changed the mode of a kept directory"
        )
        assert (tree / "top").exists(), "something that had to survive is gone"
    finally:
        closed.chmod(0o755)


@pytest.mark.parametrize(
    "name", ["systemd-private-x", ".X11-unix", "tmux-1000", ".sweeping-orphan"]
)
def test_a_reserved_name_is_kept(tmp_path: Path, name: str) -> None:
    """A reserved name is kept."""
    tree = make_tree(tmp_path, name)
    assert reason(sweep(tmp_path, tree)) == "reserved", (
        "the tree was not kept for the expected reason"
    )
    assert tree.exists(), "something that had to survive is gone"


def test_a_directory_reached_through_a_link_is_kept(tmp_path: Path) -> None:
    """A directory reached through a link is kept."""
    real = tmp_path / "real"
    real.mkdir()
    tree = make_tree(real)
    (tmp_path / "alias").symlink_to(real)
    assert reason(sweep(tmp_path, tmp_path / "alias" / "tree")) == "linked-parent", (
        "the tree was not kept for the expected reason"
    )
    assert tree.exists(), "something that had to survive is gone"


@pytest.mark.parametrize(
    "rules",
    [
        tree_module.Rules(os.getuid(), float("inf"), max_depth=1),
        tree_module.Rules(os.getuid(), float("inf"), max_entries=1),
    ],
    ids=["depth", "entries"],
)
def test_a_tree_beyond_the_walk_bounds_is_kept(
    tmp_path: Path, rules: tree_module.Rules
) -> None:
    """A tree beyond the walk bounds is kept."""
    tree = make_tree(tmp_path)
    descriptor = os.open(tmp_path, os.O_RDONLY)
    try:
        with pytest.raises(tree_module.Kept, match="too-"):
            tree_module.inspect(descriptor, str(tree), rules, Host().snapshot(()))
    finally:
        os.close(descriptor)


@pytest.mark.skipif(os.getuid() == 0, reason="root reads everything")
def test_every_process_that_cannot_be_inspected_is_counted(tmp_path: Path) -> None:
    """Other accounts' processes are as unseen as the sweeper's own."""
    proc = fake_proc(tmp_path)
    closed = []
    for number, uid in enumerate((os.getuid(), os.getuid() + 1)):
        process = proc / f"419499{number}"
        (process / "fd").mkdir(parents=True)
        (process / "status").write_text(f"Uid:\t{uid}\t0\t0\t0\n")
        (process / "fd").chmod(0)
        closed.append(process / "fd")
    try:
        assert Host(proc).snapshot(()).hidden_processes == 2, (
            "an uninspectable process was not counted"
        )
    finally:
        for descriptors in closed:
            descriptors.chmod(0o755)


def test_the_tree_the_sweep_itself_is_run_from_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sweep started inside a tree does not remove it from under itself."""
    tree = make_tree(tmp_path)
    monkeypatch.chdir(tree / "a")
    assert reason(sweep(tmp_path, tree)) in {"in-use", "referenced"}, "expected kept"
    assert (tree / "top").exists(), "expected the tree to stay"


def test_a_parent_swapped_for_a_link_is_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No component of a candidate's directory is followed if it is a link."""
    real = tmp_path / "real"
    (real / "inner").mkdir(parents=True)
    tree = make_tree(real / "inner")
    (tmp_path / "alias").symlink_to(real)
    # As if the link appeared just after the path had been checked.
    monkeypatch.setattr(os.path, "realpath", lambda path, **_: os.fspath(path))
    report = sweep(tmp_path, tmp_path / "alias" / "inner" / "tree")
    assert reason(report) == "linked-parent", "expected the link to be refused"
    assert tree.exists(), "expected the tree to stay"


def test_every_name_counts_towards_the_entry_bound(tmp_path: Path) -> None:
    """Hard links to one file are separate entries."""
    tree = make_tree(tmp_path)
    for number in range(20):
        (tree / f"link{number}").hardlink_to(tree / "top")
    age(tree)
    rules = tree_module.Rules(os.getuid(), float("inf"), max_entries=10)
    descriptor = os.open(tmp_path, os.O_RDONLY)
    try:
        with pytest.raises(tree_module.Kept, match="too-large"):
            tree_module.inspect(descriptor, str(tree), rules, Host().snapshot(()))
    finally:
        os.close(descriptor)


def test_a_tree_of_exactly_the_entry_bound_is_inspected(tmp_path: Path) -> None:
    """The bound is the largest tree still judged: five entries here."""
    tree = make_tree(tmp_path)
    rules = tree_module.Rules(os.getuid(), float("inf"), max_entries=5)
    descriptor = os.open(tmp_path, os.O_RDONLY)
    try:
        found = tree_module.inspect(descriptor, str(tree), rules, Host().snapshot(()))
    finally:
        os.close(descriptor)
    assert len(found.entries) == 5, sorted(found.entries)
