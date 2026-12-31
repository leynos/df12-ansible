"""Disposable fixtures for the stale-scratch-sweep tests.

Every tree is built below the test's own temporary directory. Nothing here
sweeps a real temporary directory or home directory.
"""

import collections.abc as cabc
import contextlib
import dataclasses as dc
import os
import subprocess
import sys
import time
from pathlib import Path

from scratch_sweep.activity import Host, Scanner, Snapshot
from scratch_sweep.quarantine import Journal
from scratch_sweep.sweep import Candidate, Report, Sweeper

APP = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/rust_cleanup"
    / "files/stale_scratch_sweep"
)

DAY = 86_400.0


def age(path: Path, days: float = 10) -> None:
    """Set the times of a tree, deepest first, to ``days`` ago."""
    then = time.time() - days * DAY
    if path.is_dir() and not path.is_symlink():
        for child in path.iterdir():
            age(child, days)
    os.utime(path, (then, then), follow_symlinks=False)


def make_tree(root: Path, name: str = "tree") -> Path:
    """Return an idle tree with a file two levels down."""
    tree = root / name
    (tree / "a" / "b").mkdir(parents=True)
    (tree / "a" / "b" / "file").write_text("data")
    (tree / "top").write_text("data")
    age(tree)
    return tree


def listing(path: Path) -> list[str]:
    """Return every entry below a directory, relative to it."""
    return sorted(str(entry.relative_to(path)) for entry in path.rglob("*"))


@dc.dataclass(slots=True)
class Meddler:
    """A host that changes the fixture just before one of its scans.

    A batch is scanned to judge it (1), again before anything is renamed (2)
    and after the renames (3).
    """

    at: int = 0
    act: cabc.Callable[[], object] = lambda: None
    held: set[int] = dc.field(default_factory=set)
    scans: int = 0

    def snapshot(self, watched: tuple[str, ...]) -> Snapshot:
        """Act if this is the chosen scan, then scan."""
        self.scans += 1
        if self.scans == self.at:
            self.act()
        found = Host().snapshot(watched)
        if self.scans == self.at:
            found.inodes.update(self.held)
        return found


def sweep(
    base: Path, *paths: Path, host: Scanner | None = None, dry_run: bool = False
) -> Report:
    """Sweep named fixtures with a one-day idle age."""
    sweeper = Sweeper(Journal(base / "journal"), host or Host(), dry_run=dry_run)
    return sweeper.run(Candidate(str(path), DAY) for path in paths)


def reason(report: Report) -> str:
    """Return why the single candidate was kept."""
    assert not report.removed, report.removed
    ((_, why),) = report.kept
    return why


@contextlib.contextmanager
def holder(
    code: str,
    *args: str,
    cwd: str | None = None,
    env: cabc.Mapping[str, str] | None = None,
) -> cabc.Iterator[None]:
    """Run a process that does ``code`` and then waits."""
    script = f"{code}\nprint('ready', flush=True)\nimport sys; sys.stdin.read()"
    with subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed interpreter, fixture arguments
        [sys.executable, "-c", script, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        cwd=cwd,
        env=env,
    ) as process:
        assert process.stdout is not None, "expected process.stdout is not None"
        assert process.stdout.readline().strip() == b"ready", (
            "expected process.stdout.readline().strip() == b'ready'"
        )
        try:
            yield
        finally:
            process.communicate()


def fake_proc(base: Path, *, mounts: str = "", locks: str = "") -> Path:
    """Write a process filesystem holding only the given tables."""
    proc = base / "proc"
    (proc / "self").mkdir(parents=True)
    table = "1 1 0:1 / / rw - x x rw\n"
    if mounts:
        table += f"2 1 0:2 / {mounts} rw - x x rw\n"
    (proc / "self" / "mountinfo").write_text(table)
    (proc / "locks").write_text(locks)
    return proc
