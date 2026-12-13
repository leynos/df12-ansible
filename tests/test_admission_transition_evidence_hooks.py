"""The evidence plugin's controller and worker behaviour at its hook boundary.

Under pytest-xdist every worker loads the plugin, but only the controller may
clean the previous run's files and judge the merged evidence. A worker that
judged would fail for evidence only the other workers hold, and a controller
that read only its own file would ignore every worker's. These tests call the
real hooks with a fake session and read the observable outcomes: the files on
disk and the session's exit status. The real xdist run is the Make target
itself, whose evidence counts match across serial and `-n 2` runs.
"""

from __future__ import annotations

import json
import types
import typing as typ

import admission_transition_evidence as plugin
import pytest
from admission_transition_trace import load_aggregate_trace

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

NODE = "tests/suite.py::test_node"
WORKER_SUFFIXES = ("gw0", "gw1")


class _Plugins:
    """A plugin manager with no terminal reporter."""

    @staticmethod
    def get_plugin(name: str) -> None:
        """Report every plugin as absent, so the plugin prints its lines."""
        del name


def _session() -> types.SimpleNamespace:
    """Return a fake session that records the exit status the plugin sets."""
    return types.SimpleNamespace(
        config=types.SimpleNamespace(pluginmanager=_Plugins()),
        exitstatus=pytest.ExitCode.OK,
    )


def _write(path: pathlib.Path, examples: list[dict[str, object]]) -> None:
    """Write one trace file holding ``examples``."""
    path.write_text(json.dumps({"examples": examples}), encoding="utf-8")


def _call(nodeid: str, outcome: str) -> None:
    """Record a call phase of ``outcome`` for ``nodeid`` as pytest would."""
    report = types.SimpleNamespace(nodeid=nodeid, when="call", outcome=outcome)
    plugin.pytest_runtest_logreport(typ.cast("typ.Any", report))


def _passing_call(nodeid: str) -> None:
    """Record a passing call phase for ``nodeid`` as pytest would."""
    _call(nodeid, "passed")


@pytest.fixture
def trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> cabc.Iterator[pathlib.Path]:
    """Point the plugin at a temporary controller trace and one required node."""
    base = tmp_path / "trace.json"
    monkeypatch.setenv("ADMISSION_TRANSITION_TRACE", str(base))
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    monkeypatch.setattr("admission_transition_suite.REQUIRED_NODE_IDS", (NODE,))
    plugin._OUTCOMES.clear()
    yield base
    plugin._OUTCOMES.clear()


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, False), ("", False), ("gw0", True)],
    ids=["unset", "empty", "set"],
)
def test_only_a_non_empty_worker_variable_marks_a_worker(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: bool
) -> None:
    """The plugin treats a process as a worker only when xdist names it."""
    if value is None:
        monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
    else:
        monkeypatch.setenv("PYTEST_XDIST_WORKER", value)

    assert plugin._is_worker() is expected, f"PYTEST_XDIST_WORKER={value!r}"


def test_the_controller_clears_the_previous_runs_files(trace: pathlib.Path) -> None:
    """A controller start removes its stale trace and every stale worker file."""
    _write(trace, [])
    stale = [trace.with_name(f"{trace.name}.{suffix}") for suffix in WORKER_SUFFIXES]
    for path in stale:
        _write(path, [])

    plugin.pytest_sessionstart(typ.cast("typ.Any", _session()))

    assert not trace.exists(), "the controller must clear its own stale trace"
    assert not any(path.exists() for path in stale), (
        "the controller must clear every stale worker trace"
    )


def test_a_worker_start_leaves_the_other_files_alone(
    monkeypatch: pytest.MonkeyPatch, trace: pathlib.Path
) -> None:
    """A worker clears only its own file, never the controller's or a peer's."""
    own = trace.with_name(f"{trace.name}.gw0")
    peer = trace.with_name(f"{trace.name}.gw1")
    for path in (trace, own, peer):
        _write(path, [])
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")

    plugin.pytest_sessionstart(typ.cast("typ.Any", _session()))

    assert not own.exists(), "a worker must start from an empty trace of its own"
    assert trace.exists(), "a worker must not clear the controller's trace"
    assert peer.exists(), "a worker must not clear another worker's trace"


def test_the_controller_judges_the_merged_worker_evidence(
    trace: pathlib.Path,
) -> None:
    """Evidence held only in a worker's file satisfies the controller's verdict."""
    _write(
        trace.with_name(f"{trace.name}.gw0"),
        [
            {"kind": "node", "node": NODE, "completed": True},
            {"kind": "generated", "completed": True, "transitions": [1]},
        ],
    )
    _passing_call(NODE)
    session = _session()

    plugin.pytest_sessionfinish(typ.cast("typ.Any", session), 0)

    assert session.exitstatus == pytest.ExitCode.OK, (
        "worker evidence must count towards the controller's verdict"
    )


def test_the_controller_fails_when_no_evidence_exists(trace: pathlib.Path) -> None:
    """Without any trace the controller fails the session."""
    _passing_call(NODE)
    session = _session()

    plugin.pytest_sessionfinish(typ.cast("typ.Any", session), 0)

    assert session.exitstatus == pytest.ExitCode.TESTS_FAILED, (
        "a run with no recorded evidence must fail"
    )


def test_a_worker_never_judges(
    monkeypatch: pytest.MonkeyPatch,
    trace: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A worker holds only its share of the evidence, so it must not fail the run."""
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    session = _session()

    plugin.pytest_sessionfinish(typ.cast("typ.Any", session), 0)

    assert session.exitstatus == pytest.ExitCode.OK, "a worker must not fail the run"
    assert "admission-transitions" not in capsys.readouterr().out, (
        "a worker must not publish a verdict"
    )


def test_a_malformed_worker_trace_fails_loudly(trace: pathlib.Path) -> None:
    """A corrupt worker file is an error, never silently treated as no evidence."""
    trace.with_name(f"{trace.name}.gw0").write_text("{not json", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        load_aggregate_trace(trace)


def test_a_missing_worker_trace_is_not_evidence(trace: pathlib.Path) -> None:
    """Without worker files the aggregate holds only the controller's records."""
    _write(trace, [{"kind": "node", "node": NODE, "completed": True}])

    merged = load_aggregate_trace(trace)

    assert merged["completed_generated"] == 0, (
        "no worker file means no generated examples"
    )


NODE_RECORD = {"kind": "node", "node": NODE, "completed": True}
GENERATED_RECORD = {"kind": "generated", "completed": True, "transitions": [1]}


@pytest.mark.parametrize(
    "case",
    [
        ("failed", [NODE_RECORD, GENERATED_RECORD], f"{NODE}: call was failed"),
        ("skipped", [NODE_RECORD, GENERATED_RECORD], f"{NODE}: call was skipped"),
        ("passed", [GENERATED_RECORD], f"{NODE}: no execution evidence"),
        ("passed", [NODE_RECORD], "the generated property completed no examples"),
    ],
    ids=["failed-call", "skipped-call", "no-node-record", "no-generated-example"],
)
def test_each_controller_obligation_fails_the_session_on_its_own(
    trace: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, list[dict[str, object]], str],
) -> None:
    """Every other obligation is met, so only the named one can fail the run."""
    call, records, problem = case
    _write(trace.with_name(f"{trace.name}.gw0"), records)
    _call(NODE, call)
    session = _session()

    plugin.pytest_sessionfinish(typ.cast("typ.Any", session), 0)

    assert session.exitstatus == pytest.ExitCode.TESTS_FAILED, (
        f"the run must fail when: {problem}"
    )
    assert f"  - {problem}" in capsys.readouterr().out, "the cause must be printed"
