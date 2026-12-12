"""Report-wide bounds and command status in the fixture's failure diagnostics.

Each line was already clipped, but a command printing thousands of lines could
still flood the CI log, and a command that failed with nothing on stdout was
reported as having printed nothing. The report is bounded per section with a
visible marker, keeps every section heading, and names a failed command's
status and error.

Run with::

    uv run pytest tests/test_codegraph_fixture_diagnostics_bounds.py
"""

from __future__ import annotations

import subprocess
import types

import pytest
from codegraph_fixture_world import ENGINE_PID, Script, load_scenario_module

SECTION_HEADINGS = (
    "unit codegraph-engine.service:",
    "journal tail for codegraph-engine.service:",
    "journal attribution for codegraph-engine.service:",
    "engine process scan:",
)


@pytest.fixture(name="diagnostics")
def diagnostics_fixture(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Return the diagnostics module with a quiet process scan and event log."""
    module = load_scenario_module("codegraph_fixture_diagnostics")
    monkeypatch.setattr(module, "engine_processes", Script({ENGINE_PID}))
    monkeypatch.setattr(module, "cgroup_for", Script("/system.slice/x.service"))
    monkeypatch.setattr(module, "process_start_ticks", Script(1))
    monkeypatch.setattr(module, "read_events", Script([]))
    return module


def _answering(returncode: int, stdout: bytes, stderr: bytes = b"") -> object:
    """Build a command runner that answers every command the same way.

    Returns
    -------
    object
        A ``run_command`` stand-in.
    """

    def run(argv: list[str], **_kwargs: object) -> object:
        """Answer with the fixed result."""
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    return run


def test_a_flood_of_output_is_bounded_with_a_marker_per_section(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten thousand short lines cannot make the report unbounded."""
    flood = b"\n".join(b"line %d" % index for index in range(10_000))
    monkeypatch.setattr(diagnostics, "run_command", _answering(0, flood))

    report = diagnostics.diagnostics()
    lines = report.splitlines()

    assert len(lines) <= diagnostics.DIAGNOSTIC_REPORT_LINES, (
        f"{len(lines)} lines exceed the report bound"
    )
    assert report.count("more lines omitted") == 3, "each flooded section is marked"
    for heading in SECTION_HEADINGS:
        assert heading in lines, f"section {heading!r} lost its context"
    assert "  line 0" in lines, "the first lines of a section are kept"


def test_the_whole_report_is_bounded_however_many_units(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Many units each within their section bound still meet one report bound."""
    flood = b"\n".join(b"line %d" % index for index in range(10_000))
    monkeypatch.setattr(diagnostics, "run_command", _answering(0, flood))
    units = tuple(f"unit-{index}.service" for index in range(50))

    report = diagnostics.diagnostics(units)
    lines = report.splitlines()

    assert len(lines) <= diagnostics.DIAGNOSTIC_REPORT_LINES, (
        f"{len(lines)} lines exceed the report bound"
    )
    assert "diagnostics truncated" in lines[-1], "the cut must be marked"


def test_a_failed_command_reports_its_status_and_error(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Status 1 with an error and no stdout is a failure, not silence."""
    monkeypatch.setattr(
        diagnostics,
        "run_command",
        _answering(1, b"", b"No journal files were found.\n"),
    )

    report = diagnostics.diagnostics()

    assert "printed nothing" not in report, f"a failure was hidden: {report!r}"
    assert "exited with status 1" in report, f"status missing: {report!r}"
    assert "No journal files were found." in report, f"stderr missing: {report!r}"


def test_a_failed_command_keeps_what_it_printed(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Partial stdout from a failed command is still shown after the status."""
    monkeypatch.setattr(
        diagnostics, "run_command", _answering(3, b"partial\n", b"boom\n")
    )

    lines = diagnostics.diagnostics().splitlines()

    assert "  partial" in lines, f"stdout was dropped: {lines!r}"
    assert any("status 3" in line and "boom" in line for line in lines), lines


def test_a_long_error_is_clipped(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The status line is bounded like every other line."""
    monkeypatch.setattr(diagnostics, "run_command", _answering(1, b"", b"x" * 5_000))

    lines = diagnostics.diagnostics().splitlines()

    assert all(len(line) <= diagnostics.DIAGNOSTIC_LINE_LIMIT + 2 for line in lines), (
        "a line exceeded the clip"
    )
