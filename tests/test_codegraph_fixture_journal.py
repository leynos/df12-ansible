"""Unit tests for running journalctl and reporting its failures.

A failed query is not an empty one: the reader must name the exit status and a
bounded slice of stderr, so a broken journal is never reported as a run that
logged nothing.

Run with::

    uv run pytest tests/test_codegraph_fixture_journal.py
"""

from __future__ import annotations

import subprocess
import types

import pytest
from codegraph_fixture_world import INVOCATION, fake_timing, load_scenario_module


@pytest.fixture(name="journal", scope="module")
def journal_fixture() -> types.ModuleType:
    """Return the journal reading module."""
    return load_scenario_module("codegraph_fixture_journal")


@pytest.fixture(name="liveness", scope="module")
def liveness_fixture() -> types.ModuleType:
    """Return the liveness reader module."""
    return load_scenario_module("codegraph_fixture_liveness")


def _completed(returncode: int, stdout: bytes, stderr: bytes) -> object:
    """Script one journalctl run's result.

    Returns
    -------
    subprocess.CompletedProcess
        The scripted result.
    """
    return subprocess.CompletedProcess(["journalctl"], returncode, stdout, stderr)


def test_a_successful_empty_query_is_empty_not_an_error(
    journal: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exit zero with no output is a legitimate empty answer."""
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: _completed(0, b"", b""))

    assert not journal.query_journal(["-u", "x"], 1.0), "must be empty"


def test_a_failed_query_reports_status_and_bounded_stderr(
    journal: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A nonzero exit raises with the status and clipped stderr."""
    noise = b"Failed to open journal: " + b"x" * 5000
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: _completed(1, b"", noise))

    with pytest.raises(journal.JournalQueryError) as raised:
        journal.query_journal(["-u", "x"], 1.0)

    text = str(raised.value)
    assert "exited 1" in text, text
    assert "Failed to open journal" in text, text
    assert len(text) < 400, f"stderr was not bounded: {len(text)}"


def test_the_reader_names_a_failed_query_not_a_missing_record(
    journal: types.ModuleType, liveness: types.ModuleType
) -> None:
    """The final cause of a read whose journal kept failing is the failure."""
    del journal

    def broken(_argv: list[str], _timeout: float) -> str:
        """Fail like a journalctl that cannot open the journal."""
        message = "journalctl exited 1: Failed to open journal"
        raise liveness.JournalQueryError(message)

    with pytest.raises(liveness.MissingOutcomeError) as raised:
        liveness.read_outcome(
            INVOCATION, 100, liveness.Environment(broken, fake_timing().timing)
        )

    assert "exited 1: Failed to open journal" in raised.value.reason, (
        raised.value.reason
    )
    assert liveness.NO_RECORD not in raised.value.reason, raised.value.reason


@pytest.mark.parametrize(
    ("shown", "expected"),
    [
        (
            f"InvocationID={INVOCATION}\nExecMainPID=42\nExecMainStartTimestampMonotonic=7\n",
            (42, 7),
        ),
        (
            f"InvocationID={'e' * 32}\nExecMainPID=42\nExecMainStartTimestampMonotonic=7\n",
            None,
        ),
        (
            f"InvocationID={INVOCATION}\nExecMainPID=0\nExecMainStartTimestampMonotonic=7\n",
            None,
        ),
        (
            f"InvocationID={INVOCATION}\nExecMainPID=x\nExecMainStartTimestampMonotonic=7\n",
            None,
        ),
        (
            f"InvocationID={INVOCATION}\nExecMainPID=42\nExecMainStartTimestampMonotonic=\n",
            None,
        ),
        (f"InvocationID={INVOCATION}\nExecMainPID=42\n", None),
        ("", None),
    ],
)
def test_run_facts_need_this_invocation_a_pid_and_a_start(
    journal: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    shown: str,
    expected: tuple[int, int] | None,
) -> None:
    """Only a matching, fully numeric, nonzero-PID answer yields facts."""
    monkeypatch.setattr(
        subprocess, "run", lambda *_a, **_k: _completed(0, shown.encode(), b"")
    )

    facts = journal.systemd_run_facts(INVOCATION, 1.0)

    got = None if facts is None else (facts.main_pid, facts.started_monotonic_usec)
    assert got == expected, f"{shown!r} gave {got!r}"
