"""Tests for how the Molecule journald fixture uses up a file system's room.

journald keeps writing while the fixture measures and allocates, so the figure
the fixture read may be wrong by the time it uses it. These tests play journald
against ``trip``, taking or freeing space at the moments that matter.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest

if typ.TYPE_CHECKING:
    import types

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/system"
    / "molecule/rocky10/files/journald_fixture.py"
)
NO_SPACE = "fallocate: fallocate failed: No space left on device"


def _load() -> types.ModuleType:
    """Load the fixture afresh, leaving no bytecode beside it."""
    spec = importlib.util.spec_from_file_location("journald_fixture", FIXTURE)
    assert spec is not None, f"cannot import {FIXTURE}"
    assert spec.loader is not None, f"no loader for {FIXTURE}"
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


@dataclasses.dataclass(slots=True)
class Disk:
    """A file system of ``free`` KiB, and a journald that uses it too.

    Attributes
    ----------
    free : int
        Free space in KiB.
    taken : list[int]
        KiB journald takes just after each measurement, in turn.
    freed : list[int]
        KiB journald gives back during each round of writing, in turn.
    fallen : bool
        Whether journald has fallen back to the runtime journal.
    """

    free: int = 24576
    taken: list[int] = dataclasses.field(default_factory=list)
    freed: list[int] = dataclasses.field(default_factory=list)
    fallen: bool = False

    def measure(self) -> int:
        """Report the free space, then let journald take some of it."""
        seen = self.free
        if self.taken:
            self.free -= self.taken.pop(0)
        return seen

    def run(self, *argv: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        """Do what ``fallocate -l`` does, leaving a partial file when it fails."""
        program, _, length, target = argv
        assert program == "fallocate", f"unexpected command {argv}"
        size = int(length.removesuffix("K").removesuffix("M"))
        size *= 1024 if length.endswith("M") else 1
        Path(target).touch()
        if size > self.free and Path(target).name != "ballast":
            if check:
                raise subprocess.CalledProcessError(1, argv, "", NO_SPACE)
            return subprocess.CompletedProcess(argv, 1, "", NO_SPACE)
        if Path(target).name != "ballast":
            self.free -= size
        return subprocess.CompletedProcess(argv, 0, "", "")

    def write(self, _count: int, tag: str) -> None:
        """Fall back once a round of writing finds no room left."""
        if tag != "fixture-trip":
            return
        if self.freed:
            self.free += self.freed.pop(0)
        self.fallen = self.free <= 1024


def _trip(disk: Disk, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Run the fixture's ``trip`` against *disk*."""
    fixture = _load()
    flag = root / "flushed"
    flag.touch()

    def write(count: int, tag: str) -> None:
        """Let the disk answer, and drop the flag if journald fell back."""
        disk.write(count, tag)
        if disk.fallen:
            flag.unlink()

    monkeypatch.setattr(fixture, "PERSISTENT", root)
    monkeypatch.setattr(fixture, "BALLAST", root / "ballast")
    monkeypatch.setattr(fixture, "FLAG", flag)
    monkeypatch.setattr(fixture, "free_kib", disk.measure)
    monkeypatch.setattr(fixture, "sh", disk.run)
    monkeypatch.setattr(fixture, "write_messages", write)
    monkeypatch.setattr(fixture.time, "sleep", lambda _seconds: None)
    fixture.trip()


@pytest.mark.parametrize(
    "taken", [[8192], [8192, 4096, 2048]], ids=["once", "repeatedly"]
)
def test_room_taken_after_measuring_is_measured_again(
    taken: list[int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale figure costs one attempt, and its partial file is removed.

    Parameters
    ----------
    taken : list[int]
        KiB journald takes after each of the first measurements.
    tmp_path : Path
        The stand-in for the persistent journal's file system.
    monkeypatch : pytest.MonkeyPatch
        Replaces the fixture's host.
    """
    disk = Disk(taken=list(taken))
    attempts = len(taken) + 1

    _trip(disk, monkeypatch, tmp_path)

    assert disk.fallen, "journald fell back"
    assert disk.free == 1024, "and only the intended room is left"
    assert len(list(tmp_path.glob("ballast?*"))) == 1, (
        f"{attempts} attempts leave one file"
    )


def test_room_that_appears_later_is_used_up_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A vacuum after the allocation must not leave journald room to carry on.

    Parameters
    ----------
    tmp_path : Path
        The stand-in for the persistent journal's file system.
    monkeypatch : pytest.MonkeyPatch
        Replaces the fixture's host.
    """
    disk = Disk(freed=[8192])

    _trip(disk, monkeypatch, tmp_path)

    assert disk.fallen, "journald fell back on a later round"
    assert disk.free == 1024, "the room that appeared was taken"


def test_room_that_never_holds_still_ends_with_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The attempts are bounded, and the last complaint of the tool is shown.

    Parameters
    ----------
    tmp_path : Path
        The stand-in for the persistent journal's file system.
    monkeypatch : pytest.MonkeyPatch
        Replaces the fixture's host.
    """
    disk = Disk(free=10_000_000, taken=[5000] * 1000)

    with pytest.raises(SystemExit, match="No space left on device"):
        _trip(disk, monkeypatch, tmp_path)


def test_a_failed_command_shows_what_it_said() -> None:
    """A traceback that names only the exit status leaves the cause to guesswork."""
    fixture = _load()

    with pytest.raises(subprocess.CalledProcessError) as raised:
        fixture.sh(sys.executable, "-c", "import sys; sys.exit('out of room')")

    assert raised.value.__notes__ == ["stderr: out of room"], "stderr is attached"
