"""Unit tests for the CodeGraph fixture's failure diagnostics.

The container is destroyed with the scenario, so the diagnostics block is the
only guest evidence a failed CI run keeps. It must therefore never raise, and
its output must stay bounded. These patch the module's own process and command
boundaries; the behavioural boundary is in ``test_codegraph_fixture_behaviour.py``.

Run with::

    uv run pytest tests/test_codegraph_fixture_diagnostics.py
"""

from __future__ import annotations

import json
import subprocess
import types
import typing as typ

import pytest
from codegraph_fixture_world import ENGINE_PID, Script, load_scenario_module

LINE_LIMIT = 300
JOURNAL_LINES = 20


@pytest.fixture(name="diagnostics")
def diagnostics_fixture() -> types.ModuleType:
    """Return the diagnostics module."""
    return load_scenario_module("codegraph_fixture_diagnostics")


def _answer(stdout: bytes) -> typ.Any:  # ruff: ignore[any-type] - a recording callable.
    """Build a command runner that records its argv and prints *stdout*.

    Returns
    -------
    object
        A callable with an ``argvs`` list of every invocation.
    """

    class Runner:
        """Record each argv and answer with fixed output."""

        def __init__(self) -> None:
            """Start with no invocations."""
            self.argvs: list[list[str]] = []

        def __call__(self, argv: list[str], **_kwargs: object) -> object:
            """Record one invocation and answer it."""
            self.argvs.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, stdout, b"")

    return Runner()


def test_diagnostics_survive_failing_commands(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Evidence gathering reports its own failures instead of raising."""

    def broken(argv: list[str], **_kwargs: object) -> object:
        """Time out like a hung systemctl."""
        raise subprocess.TimeoutExpired(argv, 5)

    monkeypatch.setattr(diagnostics, "run_command", broken)
    monkeypatch.setattr(diagnostics, "engine_processes", Script({ENGINE_PID}))
    monkeypatch.setattr(diagnostics, "cgroup_for", Script(OSError("gone")))

    report = diagnostics.diagnostics()

    assert "failed" in report, f"command failures must be reported; got {report!r}"
    assert f"pid {ENGINE_PID}" in report, "the process scan must be included"


@pytest.mark.parametrize(
    ("patched", "error"),
    [
        ("cgroup_for", RuntimeError("process has no unified cgroup entry")),
        ("process_start_ticks", ValueError("malformed stat")),
        ("process_start_ticks", IndexError("short stat")),
    ],
)
def test_diagnostics_survive_unexpected_procfs_errors(
    diagnostics: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    patched: str,
    error: Exception,
) -> None:
    """A malformed procfs entry must not abort the evidence the CI log needs."""
    monkeypatch.setattr(diagnostics, "run_command", Script(OSError("no tool")))
    monkeypatch.setattr(diagnostics, "engine_processes", Script({ENGINE_PID}))
    monkeypatch.setattr(diagnostics, patched, Script(error))

    report = diagnostics.diagnostics()

    assert f"pid {ENGINE_PID}: unreadable" in report, f"got {report!r}"


def test_diagnostics_survive_a_scan_that_fails_outright(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A process scan raising anything at all is reported, not propagated."""
    monkeypatch.setattr(diagnostics, "run_command", Script(OSError("no tool")))
    monkeypatch.setattr(diagnostics, "engine_processes", Script(ValueError("x")))

    report = diagnostics.diagnostics()

    assert "scan failed" in report, f"got {report!r}"


def test_diagnostics_survive_a_start_event_that_is_not_a_record(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A log line that parses to a non-object must not raise AttributeError."""
    monkeypatch.setattr(diagnostics, "run_command", Script(OSError("no tool")))
    monkeypatch.setattr(diagnostics, "engine_processes", Script(set()))
    monkeypatch.setattr(diagnostics, "read_events", Script(["not a record"]))

    report = diagnostics.diagnostics()

    assert "recent start events: <unreadable" in report, f"got {report!r}"


def test_a_long_command_line_is_clipped(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No diagnostic line may exceed the bound, however long the tool's output."""
    monkeypatch.setattr(diagnostics, "run_command", _answer(b"x" * 5000 + b"\n"))
    monkeypatch.setattr(diagnostics, "engine_processes", Script(set()))
    monkeypatch.setattr(diagnostics, "read_events", Script([]))

    report = diagnostics.diagnostics()

    longest = max(len(line) for line in report.splitlines())
    assert longest <= LINE_LIMIT + len("  "), f"a {longest}-character line escaped"
    assert "x" * LINE_LIMIT in report, "the clipped line must still be present"


def test_the_journal_tail_is_bounded(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The journal is asked for a fixed number of lines, never the whole log."""
    runner = _answer(b"ok\n")
    monkeypatch.setattr(diagnostics, "run_command", runner)
    monkeypatch.setattr(diagnostics, "engine_processes", Script(set()))
    monkeypatch.setattr(diagnostics, "read_events", Script([]))

    diagnostics.diagnostics()

    journal = next(argv for argv in runner.argvs if argv[0] == "journalctl")
    position = journal.index("-n")
    assert journal[position + 1] == str(JOURNAL_LINES), f"got {journal!r}"


def test_recent_start_events_report_at_most_three_pids(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the newest three start events are summarized, oldest dropped."""
    events = [{"event": "start", "pid": pid} for pid in range(1, 8)]
    monkeypatch.setattr(diagnostics, "read_events", Script(events))

    summary = diagnostics.recent_start_events()

    assert summary == '[{"pid": 5}, {"pid": 6}, {"pid": 7}]', f"got {summary!r}"


def test_unreadable_event_data_is_reported_not_raised(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A damaged event log becomes a note in the report."""
    monkeypatch.setattr(diagnostics, "read_events", Script(ValueError("bad json")))

    summary = diagnostics.recent_start_events()

    assert summary.startswith("<unreadable"), f"got {summary!r}"


EXPECTED_PROPERTIES = [
    "InvocationID",
    "MainPID",
    "ActiveState",
    "SubState",
    "Result",
    "ExecMainStatus",
    "NRestarts",
]


@pytest.mark.parametrize(
    "units", [("codegraph-engine.service",), ("a.service", "b.service")]
)
def test_diagnostics_ask_systemctl_for_each_unit_and_every_property(
    diagnostics: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    units: tuple[str, ...],
) -> None:
    """The unit report names the unit and the seven properties, independently listed."""
    runner = _answer(b"ok\n")
    monkeypatch.setattr(diagnostics, "run_command", runner)
    monkeypatch.setattr(diagnostics, "engine_processes", Script(set()))
    monkeypatch.setattr(diagnostics, "read_events", Script([]))

    diagnostics.diagnostics(units)

    expected = [
        [
            "systemctl",
            "--system",
            "show",
            unit,
            "--property=" + ",".join(EXPECTED_PROPERTIES),
        ]
        for unit in units
    ]
    shown = [argv for argv in runner.argvs if argv[0] == "systemctl"]
    assert shown == expected, f"asked {shown!r}, expected {expected!r}"


def _longest_line(report: str) -> int:
    """Return the length of the longest line of a report.

    Returns
    -------
    int
        Characters in the longest line.
    """
    return max(len(line) for line in report.splitlines())


def test_a_long_command_error_is_bounded_but_keeps_its_context(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error message from a failing tool is clipped, not dropped or unbounded."""
    monkeypatch.setattr(
        diagnostics, "run_command", Script(RuntimeError("boom " + "y" * 5000))
    )
    monkeypatch.setattr(diagnostics, "engine_processes", Script(set()))
    monkeypatch.setattr(diagnostics, "read_events", Script([]))

    report = diagnostics.diagnostics()

    assert _longest_line(report) <= LINE_LIMIT + 2, "an error line escaped the bound"
    assert "<systemctl failed: boom" in report, "the tool and cause must survive"


def test_long_process_scan_details_are_bounded(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Procfs error text in the scan, per process or overall, is clipped."""
    monkeypatch.setattr(diagnostics, "run_command", _answer(b"ok\n"))
    monkeypatch.setattr(diagnostics, "read_events", Script([]))
    monkeypatch.setattr(diagnostics, "engine_processes", Script({ENGINE_PID}))
    monkeypatch.setattr(diagnostics, "cgroup_for", Script(RuntimeError("z" * 5000)))
    per_process = diagnostics.diagnostics()

    monkeypatch.setattr(diagnostics, "engine_processes", Script(ValueError("w" * 5000)))
    overall = diagnostics.diagnostics()

    for report in (per_process, overall):
        assert _longest_line(report) <= LINE_LIMIT + 2, "a scan line escaped the bound"
    assert f"pid {ENGINE_PID}: unreadable" in per_process, "context must survive"
    assert "scan failed" in overall, "context must survive"


def test_an_unreadable_event_log_message_is_bounded(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A damaged log's error text is clipped like every other line."""
    monkeypatch.setattr(diagnostics, "run_command", _answer(b"ok\n"))
    monkeypatch.setattr(diagnostics, "engine_processes", Script(set()))
    monkeypatch.setattr(diagnostics, "read_events", Script(ValueError("v" * 5000)))

    report = diagnostics.diagnostics()

    assert _longest_line(report) <= LINE_LIMIT + 2, "the event line escaped the bound"
    assert "recent start events: <unreadable" in report, "context must survive"


def test_diagnostics_include_the_journal_attribution_fields(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next failure must show how journald attributed the unit's records."""
    runner = _answer(b"ok\n")
    monkeypatch.setattr(diagnostics, "run_command", runner)
    monkeypatch.setattr(diagnostics, "engine_processes", Script(set()))
    monkeypatch.setattr(diagnostics, "read_events", Script([]))

    diagnostics.diagnostics()

    structured = [a for a in runner.argvs if "--output=json" in a]
    assert len(structured) == 1, f"one structured query expected: {runner.argvs!r}"
    fields = next(a for a in structured[0] if a.startswith("--output-fields="))
    wanted = {
        "_SYSTEMD_INVOCATION_ID",
        "INVOCATION_ID",
        "_PID",
        "_STREAM_ID",
        "MESSAGE",
    }
    assert wanted <= set(fields.split("=", 1)[1].split(",")), fields
    assert structured[0][structured[0].index("-n") + 1] == "20", structured[0]


def test_attribution_keeps_the_ids_when_the_message_is_long_and_first(
    diagnostics: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Clipping must drop message text, never the fields that attribute it."""
    record = {
        "MESSAGE": "m" * 5000,
        "_SYSTEMD_INVOCATION_ID": "a" * 32,
        "INVOCATION_ID": "b" * 32,
        "_PID": "8083",
        "_STREAM_ID": "c" * 32,
    }
    monkeypatch.setattr(
        diagnostics, "run_command", _answer(json.dumps(record).encode())
    )
    monkeypatch.setattr(diagnostics, "engine_processes", Script(set()))
    monkeypatch.setattr(diagnostics, "read_events", Script([]))

    report = diagnostics.diagnostics()

    section = report.split("journal attribution for", 1)[1].split("engine process", 1)[
        0
    ]
    for wanted in ("a" * 32, "b" * 32, "c" * 32, "8083"):
        assert wanted in section, f"{wanted} was clipped away: {section[:400]!r}"
    assert _longest_line(report) <= LINE_LIMIT + 2, "a line escaped the bound"
