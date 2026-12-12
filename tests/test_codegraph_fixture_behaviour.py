"""Behavioural tests for the CodeGraph fixture's command-line entry points.

These run the scenario scripts as real subprocesses, exactly as Ansible does,
with fake ``journalctl`` and ``systemctl`` executables first on ``PATH``. They
cross the process boundary the unit tests replace: argument parsing, the real
``subprocess`` calls, exit status, and what reaches stdout and stderr.

Run with::

    uv run pytest tests/test_codegraph_fixture_behaviour.py
"""

from __future__ import annotations

import os
import pathlib
import stat
import subprocess
import sys
import textwrap

import pytest
from codegraph_fixture_modules import SCENARIO_FILES
from codegraph_fixture_world import INVOCATION, start_record, timer_show

LIVENESS_SCRIPT = SCENARIO_FILES / "codegraph_fixture_liveness.py"
FAILURE_SEQUENCE = SCENARIO_FILES / "verify_failure_sequence.py"
RUN_TIMEOUT_SECONDS = 60

FAKE_JOURNALCTL = """\
#!{python}
import os, sys
args = sys.argv[1:]
if os.environ.get("FAKE_JOURNAL_HANG"):
    import time
    time.sleep(60)
if "_PID=1" in args:
    print(os.environ.get("FAKE_STARTS", ""), end="")
elif any(a.startswith("_SYSTEMD_INVOCATION_ID=") for a in args):
    print(os.environ.get("FAKE_INDEXED", ""), end="")
elif "--output=json" in args:
    print(os.environ.get("FAKE_UNIT", ""), end="")
else:
    print("fake journal tail line")
"""
FAKE_SYSTEMCTL = """\
#!{python}
import os, sys
if "codegraph-engine-liveness.timer" in sys.argv:
    print(os.environ.get("FAKE_TIMER", "ActiveState=inactive\\nLastTriggerUSec=\\nLastTriggerUSecMonotonic=0\\nNextElapseUSecRealtime=\\nNextElapseUSecMonotonic=0"))
    raise SystemExit(0)
print("InvocationID=" + os.environ.get("FAKE_INVOCATION", "fake"))
print("ExecMainPID=" + os.environ.get("FAKE_MAIN_PID", "0"))
print("ExecMainStartTimestampMonotonic=" + os.environ.get("FAKE_MAIN_START", "0"))
print("ActiveState=failed")
"""


def _install(directory: pathlib.Path, name: str, template: str) -> None:
    """Write an executable fake tool into *directory*."""
    path = directory / name
    path.write_text(textwrap.dedent(template).format(python=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture(name="fake_tools")
def fake_tools_fixture(tmp_path: pathlib.Path) -> dict[str, str]:
    """Return an environment whose ``PATH`` starts with fake journalctl and systemctl."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _install(bin_dir, "journalctl", FAKE_JOURNALCTL)
    _install(bin_dir, "systemctl", FAKE_SYSTEMCTL)
    history = tmp_path / "liveness-runs"
    history.write_text(f"{INVOCATION} 8083\n", encoding="utf-8")
    return {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "CODEGRAPH_FIXTURE_LIVENESS_HISTORY": str(history),
        "FAKE_STARTS": start_record(INVOCATION),
    }


def _run(
    script: pathlib.Path, env: dict[str, str], *args: str
) -> subprocess.CompletedProcess[str]:
    """Run a scenario script as Ansible would.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The finished process with text streams.
    """
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        check=False,
        env=env,
        text=True,
        timeout=RUN_TIMEOUT_SECONDS,
    )


def test_the_liveness_reader_prints_the_outcome_and_exits_zero(
    fake_tools: dict[str, str],
) -> None:
    """The indexed query answering is the success path of ``liveness_run.yml``."""
    record = f'{{"MESSAGE": "outcome=healthy attempt=1 pid=7", "_SYSTEMD_INVOCATION_ID": "{INVOCATION}"}}'
    env = {**fake_tools, "FAKE_INDEXED": record + "\n"}

    result = _run(LIVENESS_SCRIPT, env, INVOCATION, "1000")

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert result.stdout == "outcome=healthy attempt=1 pid=7\n", result.stdout


def test_the_liveness_reader_falls_back_to_the_unit_records(
    fake_tools: dict[str, str],
) -> None:
    """An empty indexed query still succeeds from this run's structured record."""
    record = f'{{"MESSAGE": "outcome=healthy attempt=1", "_SYSTEMD_INVOCATION_ID": "{INVOCATION}"}}'
    env = {**fake_tools, "FAKE_UNIT": record + "\n"}

    result = _run(LIVENESS_SCRIPT, env, INVOCATION, "1000")

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert result.stdout == "outcome=healthy attempt=1\n", result.stdout


LATE_RECORD = (
    '{"MESSAGE": "outcome=healthy attempt=1", "_PID": "8083",'
    ' "_STREAM_ID": "s1", "__MONOTONIC_TIMESTAMP": "5000010"}'
)


def _late_environment(fake_tools: dict[str, str], **overrides: str) -> dict[str, str]:
    """Build the environment of a run whose outcome record has no invocation ID.

    Returns
    -------
    dict[str, str]
        The fake-tool environment with the late record, this run's facts and
        any *overrides* (a history file, start records or timer state).
    """
    return {
        **fake_tools,
        "FAKE_UNIT": LATE_RECORD + "\n",
        "FAKE_INVOCATION": INVOCATION,
        "FAKE_MAIN_PID": "8083",
        "FAKE_MAIN_START": "5000000",
        **overrides,
    }


def _assert_refused_for_ownership(result: subprocess.CompletedProcess[str]) -> None:
    """Assert the reader failed closed and named PID ownership."""
    assert result.returncode == 1, f"stdout: {result.stdout!r}"
    assert "PID ownership" in result.stderr, result.stderr


def test_the_liveness_reader_finds_a_late_unattributed_stream_record(
    fake_tools: dict[str, str],
) -> None:
    """A record with no invocation ID is matched by PID, stream and history."""
    result = _run(LIVENESS_SCRIPT, _late_environment(fake_tools), INVOCATION, "1000")

    assert result.returncode == 0, f"stderr: {result.stderr!r}"
    assert result.stdout == "outcome=healthy attempt=1\n", result.stdout


def test_the_liveness_reader_refuses_a_pid_an_earlier_run_also_used(
    fake_tools: dict[str, str], tmp_path: pathlib.Path
) -> None:
    """A colliding history fails closed and says why, end to end."""
    history = tmp_path / "colliding"
    history.write_text(f"{'e' * 32} 8083\n{INVOCATION} 8083\n", encoding="utf-8")
    env = _late_environment(fake_tools, CODEGRAPH_FIXTURE_LIVENESS_HISTORY=str(history))

    _assert_refused_for_ownership(_run(LIVENESS_SCRIPT, env, INVOCATION, "1000", "3"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"FAKE_STARTS": start_record(None) + "\n" + start_record(INVOCATION)},
        {"FAKE_STARTS": start_record("e" * 32) + "\n" + start_record(INVOCATION)},
        {"FAKE_STARTS": start_record(INVOCATION) + "\n" + start_record(INVOCATION)},
        {"FAKE_TIMER": timer_show(ActiveState="active")},
    ],
)
def test_the_liveness_reader_refuses_an_incomplete_history(
    fake_tools: dict[str, str], overrides: dict[str, str]
) -> None:
    """An unlisted or repeated start or an active timer fails closed."""
    env = _late_environment(fake_tools, **overrides)

    _assert_refused_for_ownership(_run(LIVENESS_SCRIPT, env, INVOCATION, "1000", "3"))


def test_the_liveness_reader_fails_with_cause_and_evidence(
    fake_tools: dict[str, str],
) -> None:
    """Another run's record is not an outcome: exit 1, cause and diagnostics."""
    stale = '{"MESSAGE": "outcome=healthy attempt=1", "_SYSTEMD_INVOCATION_ID": "e"}'
    env = {**fake_tools, "FAKE_UNIT": stale + "\n"}

    result = _run(LIVENESS_SCRIPT, env, INVOCATION, "1000", "2")

    assert result.returncode == 1, f"stdout: {result.stdout!r}"
    expected = ("no outcome= record", "[diagnostics]", "InvocationID=fake")
    missing = [part for part in expected if part not in result.stderr]
    assert not missing, f"stderr lacks {missing!r}: {result.stderr!r}"
    assert not result.stdout, "a failed read must print no outcome"


def test_a_wedged_journalctl_fails_within_the_bound(fake_tools: dict[str, str]) -> None:
    """A hung journalctl is cut off by the time cap and reported, not waited on."""
    env = {**fake_tools, "FAKE_JOURNAL_HANG": "1"}

    result = _run(LIVENESS_SCRIPT, env, INVOCATION, "1000", "2")

    assert result.returncode == 1, f"stdout: {result.stdout!r}"
    assert "timed out" in result.stderr, result.stderr


# Point the script at a launcher that cannot exist, whatever this host holds, so
# the failure handler runs deterministically; then execute it as ``__main__``.
FAILING_LAUNCHER_DRIVER = """\
import pathlib, runpy, sys
import codegraph_fixture_clients as clients
clients.LAUNCHER = pathlib.Path("/nonexistent/codegraph-mcp")
runpy.run_path(sys.argv[1], run_name="__main__")
"""


def test_the_failure_sequence_prints_diagnostics_when_it_fails(
    fake_tools: dict[str, str],
) -> None:
    """A failing verifier writes its error and the diagnostics block to stderr."""
    env = {**fake_tools, "PYTHONPATH": str(SCENARIO_FILES)}

    result = subprocess.run(
        [sys.executable, "-c", FAILING_LAUNCHER_DRIVER, str(FAILURE_SEQUENCE)],
        capture_output=True,
        check=False,
        env=env,
        text=True,
        timeout=RUN_TIMEOUT_SECONDS,
    )

    assert result.returncode == 1, (
        f"stdout: {result.stdout!r} stderr: {result.stderr!r}"
    )
    expected = (
        "[codegraph-fixture-failure-sequence]",
        "managed launcher is missing",
        "[diagnostics]",
    )
    missing = [part for part in expected if part not in result.stderr]
    assert not missing, f"stderr lacks {missing!r}: {result.stderr!r}"
