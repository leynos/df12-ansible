"""The evidence plugin judges a real pytest-xdist run, not only fake hooks.

A minimal suite records one designated node and one generated example from two
workers' worth of tests. The run is a subprocess with ``-n 2`` and the plugin
loaded the way the Make target loads it, so the controller must merge the
workers' trace files and print its verdict.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip(
    "xdist",
    reason="pytest-xdist is absent, so a real -n 2 run cannot be exercised here",
)

pytest_plugins = ["pytester"]

TESTS = Path(__file__).resolve().parent
NODE = "test_designated.py::test_designated"
STUB_SUITE = f'REQUIRED_NODE_IDS = ("{NODE}",)\n'
SUITE = """
import admission_transition_trace as trace


def test_designated():
    trace.record_node("test_designated.py::test_designated")


def test_generated():
    trace.append_trace(
        trace.TraceExample("generated", "example", [], [], [])
    )
"""


def _isolate(
    monkeypatch: pytest.MonkeyPatch, pytester: pytest.Pytester, tmp_path: Path
) -> None:
    """Point the nested run at its own trace and drop the outer xdist identity.

    Under ``make test PYTEST_XDIST="-n 2"`` this test itself runs in a worker,
    so ``PYTEST_XDIST_WORKER`` is inherited. The nested controller would then
    act as a worker and skip its verdict.
    """
    for name in [name for name in os.environ if name.startswith("PYTEST_XDIST")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("ADMISSION_TRANSITION_TRACE", str(tmp_path / "trace.json"))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(pytester.path), str(TESTS)]))


def test_the_controller_merges_worker_traces_and_reports_the_verdict(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Two workers' evidence passes the controller's verdict under ``-n 2``."""
    pytester.makepyfile(admission_transition_suite=STUB_SUITE)
    pytester.makepyfile(test_designated=SUITE)
    _isolate(monkeypatch, pytester, tmp_path)

    result = pytester.runpytest_subprocess(
        "-n", "2", "-p", "admission_transition_evidence", "-p", "no:cacheprovider"
    )

    assert result.ret == pytest.ExitCode.OK, "a complete run must pass"
    result.stdout.fnmatch_lines([
        "*admission-transitions: nodes=1 completed_generated=1 *"
    ])


def test_a_run_missing_the_designated_node_fails_under_xdist(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Without the designated node's record the controller fails the run."""
    pytester.makepyfile(admission_transition_suite=STUB_SUITE)
    pytester.makepyfile(
        test_designated=SUITE.replace(
            'trace.record_node("test_designated.py::test_designated")', "pass"
        )
    )
    _isolate(monkeypatch, pytester, tmp_path)

    result = pytester.runpytest_subprocess(
        "-n", "2", "-p", "admission_transition_evidence", "-p", "no:cacheprovider"
    )

    assert result.ret == pytest.ExitCode.TESTS_FAILED, "missing evidence must fail"
    result.stdout.fnmatch_lines(["*admission-transitions: FAILED*"])
    result.stdout.fnmatch_lines([f"*{NODE}: no execution evidence*"])
