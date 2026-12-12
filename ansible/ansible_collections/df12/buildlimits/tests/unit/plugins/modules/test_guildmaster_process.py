"""Tests for reading a unit's main process from the proc file system."""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    guildmaster_process,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


def stat_line(start_ticks: int, comm: str = "guildmaster") -> str:
    """Build a ``/proc/<pid>/stat`` line whose 22nd field is *start_ticks*.

    Returns
    -------
    str
        The line, with fields 3 to 21 filled with zeros.
    """
    middle = " ".join(["S", *["0"] * 18])
    return f"812 ({comm}) {middle} {start_ticks} 1 2 3\n"


def write_process(
    proc: Path, pid: int, argv: list[str], *, start_ticks: int = 777
) -> Path:
    """Create one fake process directory.

    Returns
    -------
    Path
        The process's directory.
    """
    directory = proc / str(pid)
    directory.mkdir(parents=True)
    (directory / "cmdline").write_bytes(b"".join(arg.encode() + b"\0" for arg in argv))
    (directory / "stat").write_text(stat_line(start_ticks), encoding="utf-8")
    return directory


def test_the_argument_vector_and_start_time_are_read(tmp_path: Path) -> None:
    """A process is returned with its program name, options and start time."""
    write_process(tmp_path, 812, ["/usr/bin/guildmaster", "--tokens=4"])
    process = guildmaster_process.read_main_process(tmp_path, 812)
    assert process.pid == 812, process
    assert process.start_ticks == 777, process
    assert process.argv == ("/usr/bin/guildmaster", "--tokens=4"), process


def test_an_empty_argument_is_preserved(tmp_path: Path) -> None:
    """An empty argument is an argument, not the end of the vector."""
    write_process(tmp_path, 9, ["guildmaster", "", "--tokens=2"])
    argv = guildmaster_process.read_main_process(tmp_path, 9).argv
    assert argv == ("guildmaster", "", "--tokens=2"), argv


def test_a_command_name_with_spaces_and_parentheses_does_not_shift_fields(
    tmp_path: Path,
) -> None:
    """The start time is found after the last parenthesis of the name."""
    directory = write_process(tmp_path, 5, ["guildmaster"])
    (directory / "stat").write_text(stat_line(31, "a) b (c"), encoding="utf-8")
    ticks = guildmaster_process.read_main_process(tmp_path, 5).start_ticks
    assert ticks == 31, ticks


@pytest.mark.parametrize("missing", ["cmdline", "stat"])
def test_an_unreadable_process_is_refused(tmp_path: Path, missing: str) -> None:
    """A vanished process or file establishes nothing."""
    directory = write_process(tmp_path, 812, ["guildmaster", "--tokens=4"])
    (directory / missing).unlink()
    with pytest.raises(guildmaster_process.ProcessReadError, match="cannot read"):
        guildmaster_process.read_main_process(tmp_path, 812)


def test_a_process_with_no_command_line_is_refused(tmp_path: Path) -> None:
    """A zombie has an empty command line and no capacity to report."""
    directory = write_process(tmp_path, 812, ["guildmaster"])
    (directory / "cmdline").write_bytes(b"")
    with pytest.raises(guildmaster_process.ProcessReadError, match="empty"):
        guildmaster_process.read_main_process(tmp_path, 812)


def test_a_malformed_stat_file_is_refused(tmp_path: Path) -> None:
    """A truncated stat file cannot supply a start time."""
    directory = write_process(tmp_path, 812, ["guildmaster"])
    (directory / "stat").write_text("812 (guildmaster) S 1\n", encoding="utf-8")
    with pytest.raises(guildmaster_process.ProcessReadError, match="start time"):
        guildmaster_process.read_main_process(tmp_path, 812)


def test_a_process_replaced_during_the_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reused identifier has another start time, so its vector is not trusted."""
    write_process(tmp_path, 812, ["guildmaster", "--tokens=4"])
    times = iter([777, 778])
    monkeypatch.setattr(
        guildmaster_process, "_start_ticks", lambda _root, _pid: next(times)
    )
    with pytest.raises(guildmaster_process.ProcessReadError, match="replaced"):
        guildmaster_process.read_main_process(tmp_path, 812)
