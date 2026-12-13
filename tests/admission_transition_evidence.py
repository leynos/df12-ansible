"""Pytest plugin enforcing execution evidence for the admission suite.

The Make target loads this module with ``-p admission_transition_evidence``.
It fails the session unless every designated node reaches a passing call phase,
no designated node fails in setup or teardown, and the generated property
records at least one completed example. Passing collection alone therefore
cannot satisfy the target: a skipped, xfailed, missing or silently emptied case
fails, and so does a generated property that never ran.
"""

from __future__ import annotations

import os
import time
import typing as typ

import pytest
from admission_transition_nodes import missing_node_evidence, node_problems
from admission_transition_trace import (
    load_aggregate_trace,
    trace_path,
    worker_trace_paths,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from _pytest.reports import TestReport
    from _pytest.terminal import TerminalReporter

_OUTCOMES: dict[str, dict[str, str]] = {}
_CLOCK = {"started": time.monotonic()}


def pytest_sessionstart(session: pytest.Session) -> None:
    """Clear the previous run's trace and start the elapsed-time clock.

    Parameters
    ----------
    session
        The pytest session being started.
    """
    del session
    _CLOCK["started"] = time.monotonic()
    _OUTCOMES.clear()
    if _is_worker():
        trace_path().unlink(missing_ok=True)
        return
    trace_path().unlink(missing_ok=True)
    for stale in worker_trace_paths(trace_path()):
        stale.unlink(missing_ok=True)


def _is_worker() -> bool:
    """Return whether this process is an xdist worker, not the controller.

    Returns
    -------
    bool
        ``True`` inside a worker. Workers record their own trace file and leave
        judging to the controller, which sees every worker's reports and files.
    """
    return bool(os.environ.get("PYTEST_XDIST_WORKER"))


def pytest_runtest_logreport(report: TestReport) -> None:
    """Record each phase outcome for the designated-node check.

    Parameters
    ----------
    report
        One setup, call or teardown report.
    """
    nodeid = report.nodeid or ""
    when = report.when
    if not nodeid or not when:
        return
    _OUTCOMES.setdefault(nodeid, {})[when] = report.outcome


def _judge(required: cabc.Sequence[str]) -> tuple[list[str], int, int]:
    """Weigh this run's outcomes and the merged trace against ``required``.

    Parameters
    ----------
    required
        Node ids the suite must run.

    Returns
    -------
    tuple[list[str], int, int]
        The problems found, the generated examples completed, and the
        transitions recorded across every worker.
    """
    problems = node_problems(required, _OUTCOMES)
    trace = load_aggregate_trace(trace_path())
    problems.extend(missing_node_evidence(trace, required))
    completed = int(typ.cast("int", trace.get("completed_generated", 0)))
    transitions = int(typ.cast("int", trace.get("transition_count", 0)))
    if completed < 1:
        problems.append("the generated property completed no examples")
    return problems, completed, transitions


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Fail the session unless every designated obligation ran and passed.

    Parameters
    ----------
    session
        The finishing pytest session.
    exitstatus
        The exit status pytest would otherwise report.
    """
    del exitstatus
    if _is_worker():
        return
    # Imported here so `-p` loads only this plugin before collection; the
    # suite's modules register their own pytest plugins.
    from admission_transition_suite import REQUIRED_NODE_IDS

    problems, completed, transitions = _judge(REQUIRED_NODE_IDS)
    elapsed = time.monotonic() - _CLOCK["started"]
    reporter = typ.cast(
        "TerminalReporter | None",
        session.config.pluginmanager.get_plugin("terminalreporter"),
    )
    if problems:
        _write(reporter, "admission-transitions: FAILED")
        for problem in problems:
            _write(reporter, f"  - {problem}")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        return
    _write(
        reporter,
        "admission-transitions: "
        f"nodes={len(REQUIRED_NODE_IDS)} "
        f"completed_generated={completed} "
        f"transitions={transitions} "
        f"elapsed={elapsed:.1f}s",
    )


def _write(reporter: TerminalReporter | None, line: str) -> None:
    """Write one line through the terminal reporter when available.

    Parameters
    ----------
    reporter
        The terminal reporter, or ``None`` outside an interactive run.
    line
        The line to publish.
    """
    if reporter is not None:
        reporter.write_line(line)
    else:
        print(line)
