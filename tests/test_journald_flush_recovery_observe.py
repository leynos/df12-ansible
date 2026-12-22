"""Tests that the recovery script's queries write nothing.

Comparing names and sizes would miss a write that keeps the size, and a file
that is made and removed again. So each tree is stamped with a time long past
first: any write moves a file's modification time to the present, and making or
removing an entry does the same to its directory. This holds for any user,
root included, which a read-only directory would not.
"""

from __future__ import annotations

import importlib
import os
import typing as typ

import pytest
from journald_flush_recovery_support import MIB, FakeHost, load_script

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

SCRIPT = load_script()
LONG_AGO_NS = 1_000_000_000


@pytest.fixture
def host(tmp_path: Path) -> FakeHost:
    """Build a host in the memory-only state holding every stamp.

    Parameters
    ----------
    tmp_path : Path
        Disposable root standing in for ``/``.

    Returns
    -------
    FakeHost
        The host.
    """
    fake = FakeHost(root=tmp_path)
    fake.stick()
    fake.settle()
    for name in ("failed", "waiting"):
        (fake.state / name).write_text(f"{fake.now}\n", encoding="utf-8")
    fake.add_archived("system@0000-0000000000000001-0000.journal", MIB)
    return fake


def _entries(root: Path) -> list[Path]:
    """List the root and everything under it."""
    return [root, *sorted(root.rglob("*"))]


def _stamp_long_ago(root: Path) -> None:
    """Move every modification time under *root* into the past."""
    for path in _entries(root):
        os.utime(path, ns=(LONG_AGO_NS, LONG_AGO_NS))


def _snapshot(root: Path) -> dict[Path, tuple[int, int, int, int]]:
    """Record what a write would change: inode, mode, size and write time."""
    return {
        path: (info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns)
        for path in _entries(root)
        for info in (path.stat(),)
    }


def _observe(host: FakeHost) -> int:
    """Observe the host and return the runtime size it reported."""
    actions = importlib.import_module("journald_flush_actions")
    settings = SCRIPT.effective_settings(host.config, host.total)
    observation = actions.observe(host.environment(SCRIPT), settings, "active")
    return observation.runtime_bytes


def _measure(host: FakeHost) -> int:
    """Measure the runtime journal."""
    runtime = importlib.import_module("journald_flush_runtime")
    environment = typ.cast("typ.Any", host.environment(SCRIPT))
    return runtime.runtime_bytes(environment.paths)


@pytest.mark.parametrize("query", [_observe, _measure], ids=["observe", "runtime"])
def test_a_query_writes_nothing_and_runs_no_command(
    host: FakeHost, query: cabc.Callable[[FakeHost], int]
) -> None:
    """The query side reads files, writes none, even briefly, and runs no tool.

    Parameters
    ----------
    host : FakeHost
        A host in the memory-only state.
    query : collections.abc.Callable[[FakeHost], int]
        The query, which returns the runtime journal's size.
    """
    _stamp_long_ago(host.root)
    before = _snapshot(host.root)

    measured = query(host)

    assert _snapshot(host.root) == before, "a query must write nothing"
    assert host.calls == [], "and run no command"
    assert measured == 5 * MIB, "it measured the default journal"


def _rewrite(state: Path) -> None:
    """Write a stamp back with the bytes it already holds."""
    stamp = state / "room"
    stamp.write_bytes(stamp.read_bytes())


def _scratch_file(state: Path) -> None:
    """Make a file and remove it again."""
    scratch = state / "scratch"
    scratch.touch()
    scratch.unlink()


@pytest.mark.parametrize(
    "write", [_rewrite, _scratch_file], ids=["same-size", "temporary"]
)
def test_the_snapshot_sees_a_write_that_names_and_sizes_miss(
    host: FakeHost, write: cabc.Callable[[Path], None]
) -> None:
    """The check above is only worth something if these writes change it.

    Parameters
    ----------
    host : FakeHost
        A host in the memory-only state.
    write : collections.abc.Callable[[Path], None]
        A write that leaves every name and size as it was.
    """
    _stamp_long_ago(host.root)
    before = _snapshot(host.root)

    write(host.state)

    assert _snapshot(host.root) != before, "the write must show"
