"""Pytest plugin enforcing execution evidence for the admission suite.

The Make target loads this module with ``-p admission_transition_evidence``.
It fails the session unless every designated node reaches a passing call phase,
no designated node fails in setup or teardown, and the generated property
records at least one completed example. Passing collection alone therefore
cannot satisfy the target: a skipped, xfailed, missing or silently emptied case
fails, and so does a generated property that never ran.
"""

from __future__ import annotations

import time
import typing as typ

import pytest
from admission_transition_trace import load_trace, trace_path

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
    trace_path().unlink(missing_ok=True)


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
    # Imported here so `-p` loads only this plugin before collection; the
    # suite's modules register their own pytest plugins.
    from admission_transition_suite import REQUIRED_NODE_IDS

    problems = _node_problems(REQUIRED_NODE_IDS)
    trace = load_trace(trace_path())
    problems.extend(missing_node_evidence(trace, REQUIRED_NODE_IDS))
    completed = int(typ.cast("int", trace.get("completed_generated", 0)))
    transitions = int(typ.cast("int", trace.get("transition_count", 0)))
    if completed < 1:
        problems.append("the generated property completed no examples")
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


def missing_node_evidence(
    trace: cabc.Mapping[str, object], required: cabc.Sequence[str]
) -> list[str]:
    """Return required nodes with no completion record.

    Parameters
    ----------
    trace
        Parsed trace.
    required
        Node ids the suite must run.

    Returns
    -------
    list[str]
        Problems naming each missing node. Only a record whose ``kind`` is
        ``node`` and whose ``completed`` is exactly ``True`` counts.
    """
    recorded: set[str] = set()
    examples = trace.get("examples", [])
    if isinstance(examples, list):
        for example in examples:
            if not isinstance(example, dict):
                continue
            if example.get("kind") != "node" or example.get("completed") is not True:
                continue
            node = example.get("node")
            if isinstance(node, str):
                recorded.add(node)
    return [
        f"{node}: no execution evidence" for node in required if node not in recorded
    ]


def _node_problems(required: cabc.Sequence[str]) -> list[str]:
    """Describe every designated node that did not run and pass.

    Parameters
    ----------
    required
        Node ids the suite must run.

    Returns
    -------
    list[str]
        Named problems, empty when every designation passed.
    """
    problems: list[str] = []
    for node in required:
        phases = _OUTCOMES.get(node, {})
        if not phases:
            problems.append(f"{node}: never collected")
            continue
        if phases.get("call") != "passed":
            problems.append(f"{node}: call was {phases.get('call', 'missing')}")
        problems.extend(
            f"{node}: {phase} failed"
            for phase in ("setup", "teardown")
            if phases.get(phase) == "failed"
        )
    return problems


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
