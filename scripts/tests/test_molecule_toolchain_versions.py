"""Tests for the version readings taken inside the environment under test.

A version reading is only evidence when it was produced by running the program
where the probe itself runs, so the tests that matter here are the ones that
would catch a reading describing something else: a banner never asked for, a
program that could not be resolved yet still reports a version, and a
colourized banner recorded with its terminal control intact.

The record-shaped half of the same contract — that ``probe_record`` places
these readings where a reader looks for them — stays beside the probe, in
``test_molecule_toolchain_probe.py``.
"""

from __future__ import annotations

import os
import sys
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import pytest

from molecule_toolchain_versions import (
    ANSI_ESCAPE,
    first_line,
    program_readings,
    version_command,
)


def test_a_named_program_is_run_for_its_banner_not_merely_located() -> None:
    """A named program is run for its version, not merely resolved to a path.

    A path answers "is this reachable from here", which is not the question the
    printed versions have to answer. Without the banner, most of the reported
    set would carry no version at all and the record could not substantiate a
    claim that the commands this environment launches are the locked ones.
    """
    interrogated, absent = program_readings((
        sys.executable,
        "definitely-not-installed",
    ))

    assert interrogated["program"] == sys.executable, "the program must be named"
    assert interrogated["path"] == sys.executable, (
        "the resolved path must still be recorded beside the banner"
    )
    assert interrogated["version"]["argv"] == [sys.executable, "--version"], (
        "each program must be launched for its own version output"
    )
    assert interrogated["version"]["status"] == 0, (
        f"a working program must report its banner; got {interrogated['version']}"
    )
    assert interrogated["version"]["stdout"], (
        "the banner itself must be recorded, not only the exit status"
    )
    assert absent["path"] is None, "an absent program has no path"
    assert "version" not in absent, (
        "nothing was launched for a program that could not be resolved, so "
        "recording a version reading for it would be a claim never made"
    )


def test_every_program_is_reported_in_the_order_it_was_named() -> None:
    """One reading per program, in the order the caller asked for them.

    The caller pairs these readings positionally with the programs it named, so
    a reader that dropped an entry or reordered one would silently attribute a
    version to the wrong command.
    """
    programs = (sys.executable, "definitely-not-installed")

    readings = program_readings(programs)

    assert [reading["program"] for reading in readings] == list(programs), (
        f"every named program must appear under its own name, in order; got {readings}"
    )


def test_a_program_whose_banner_fails_is_recorded_rather_than_raised_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A program that resolves but exits non-zero is recorded, not raised on.

    The probe has to stay usable on a host where one tool in the set is
    misbehaving, so a banner command that fails must leave the reading intact
    and the failure legible. A reader needs the attempted command and the exit
    status together to tell an unreadable banner from one never taken at all.
    """
    program = tmp_path / "broken-tool"
    program.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)

    (reading,) = program_readings((program.name,))

    assert reading["path"] == str(program), (
        "the resolved path must still be recorded, so the failure is locatable"
    )
    assert reading["version"]["status"] == 3, (
        f"the exit status must be recorded; got {reading['version']}"
    )
    assert not reading["version"]["stdout"], "a silent failure has no banner to report"


def test_an_unexecutable_command_is_recorded_rather_than_raised() -> None:
    """A command that cannot be started at all is still a reading.

    An absent file and a missing interpreter both raise before any status
    exists, so the reading carries the error and a null status instead. Raising
    would let one unstartable command remove the description of the whole
    environment, which is what the reader consults when they already suspect
    it.
    """
    reading = version_command(["/nonexistent/tool-286", "--version"])

    assert reading["status"] is None, (
        f"a command that never ran has no exit status; got {reading}"
    )
    assert reading["error"], "the reason it could not run must be recorded"


def test_a_colourized_banner_is_recorded_uncoloured() -> None:
    """Terminal escapes never reach the recorded evidence.

    Molecule colourizes its version banner, and these readings are pasted into
    commit messages and issue reports, so the strip sits on the path from the
    subprocess to the journal and a later change must not quietly remove it.
    """
    reading = version_command([
        sys.executable,
        "-c",
        r"print('\x1b[32mmolecule 26.9.0\x1b[0m')",
    ])

    assert "\x1b" not in reading["stdout"], (
        "the recorded reading must be text, not terminal control"
    )
    assert reading["stdout"] == "molecule 26.9.0", (
        "stripping escapes must leave the version string itself intact"
    )


def test_the_ansi_pattern_matches_a_banner_and_leaves_plain_text_alone() -> None:
    """The strip is anchored on escape sequences, not on the letter after them.

    A pattern that removed too much would quietly mangle a version string that
    happens to contain a bracket, so the two directions are pinned together.
    """
    assert ANSI_ESCAPE.sub("", "\x1b[1;36mpython 3.12\x1b[0m") == "python 3.12", (
        "a colourized banner must reduce to its text"
    )
    assert ANSI_ESCAPE.sub("", "molecule 26.9.0") == "molecule 26.9.0", (
        "plain text must survive the strip unchanged"
    )


def test_the_first_line_skips_leading_blank_output() -> None:
    """A banner is the first line that says something, not the first line.

    Commands in this set do print a blank line before their banner, and a
    reading that returned that blank would report a version of ``""`` for a
    tool that answered perfectly well.
    """
    assert first_line("\n\n\x1b[0m  molecule 26.9.0  \x1b[0m\nmore\n") == (
        "molecule 26.9.0"
    ), "the leading blank must be skipped and the banner trimmed"
    # An empty result is pinned twice over: once as text, so a reducer that
    # started returning ``None`` for a silent stream is caught rather than
    # reading as "no banner", and once as empty.
    assert isinstance(first_line(""), str), "the reducer must return text, never None"
    assert not first_line(""), "an empty stream has no line to report"
    assert not first_line("\n \n"), "whitespace-only output has no banner either"
