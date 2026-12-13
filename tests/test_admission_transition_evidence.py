"""Default-gate checks for the admission transition evidence rule.

A passing pytest report is not proof that a designated transition ran: a
test body that becomes a no-op still reports a passed call. The suite records
one node entry per completed case, and the plugin requires every designated
node to have one.
"""

from __future__ import annotations

import json
import tempfile
import typing as typ
from pathlib import Path

import pytest
from admission_transition_nodes import missing_node_evidence, node_problems
from admission_transition_trace import load_aggregate_trace, trace_path
from hypothesis import given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import pathlib


def test_generated_evidence_does_not_cover_an_explicit_case() -> None:
    """A completed generated property leaves a missing explicit node visible."""
    trace = {"examples": [{"kind": "node", "node": "generated", "completed": True}]}

    assert missing_node_evidence(trace, ["explicit", "generated"]) == [
        "explicit: no execution evidence"
    ], "generated evidence must not stand in for an explicit case"


def test_every_recorded_node_is_accepted() -> None:
    """A trace with every designated node reports no problem."""
    trace = {
        "examples": [
            {"kind": "node", "node": "explicit", "completed": True},
            {"kind": "node", "node": "generated", "completed": True},
        ]
    }

    assert missing_node_evidence(trace, ["explicit", "generated"]) == [], (
        "every recorded node must be accepted"
    )


@pytest.mark.parametrize(
    "entry",
    [
        {"kind": "node", "node": "explicit", "completed": False},
        {"kind": "explicit", "node": "explicit", "completed": True},
        {"kind": "node", "node": "explicit"},
    ],
    ids=["incomplete", "wrong-kind", "no-completion-flag"],
)
def test_an_invalid_node_record_is_not_evidence(entry: dict[str, object]) -> None:
    """An incomplete or non-node record is not execution evidence."""
    trace = {"examples": [entry]}

    assert missing_node_evidence(trace, ["explicit"]) == [
        "explicit: no execution evidence"
    ], "an invalid node record must not count as evidence"


def test_a_missing_trace_reports_every_node() -> None:
    """An absent trace reports every required node as missing."""
    assert missing_node_evidence({}, ["explicit", "generated"]) == [
        "explicit: no execution evidence",
        "generated: no execution evidence",
    ], "an absent trace cannot provide execution evidence"


def _write(path: pathlib.Path, examples: list[dict[str, object]]) -> None:
    """Write one trace file holding ``examples``."""
    path.write_text(json.dumps({"examples": examples}), encoding="utf-8")


def test_worker_traces_are_merged_into_the_controllers(
    tmp_path: pathlib.Path,
) -> None:
    """Evidence written by separate xdist workers is judged as one trace."""
    base = tmp_path / "trace.json"
    _write(base, [{"kind": "node", "node": "a", "completed": True}])
    _write(
        tmp_path / "trace.json.gw0",
        [
            {"kind": "node", "node": "b", "completed": True},
            {"kind": "generated", "completed": True, "transitions": [1, 2]},
        ],
    )
    _write(
        tmp_path / "trace.json.gw1",
        [{"kind": "generated", "completed": True, "transitions": [3]}],
    )

    merged = load_aggregate_trace(base)

    assert missing_node_evidence(merged, ["a", "b"]) == [], (
        "nodes recorded by different workers must all count"
    )
    assert merged["completed_generated"] == 2, "generated examples must be summed"
    assert merged["transition_count"] == 3, "transitions must be summed"


def test_a_serial_run_has_no_worker_files(tmp_path: pathlib.Path) -> None:
    """Without workers the aggregate is the single trace."""
    base = tmp_path / "trace.json"
    _write(base, [{"kind": "node", "node": "a", "completed": True}])

    assert missing_node_evidence(load_aggregate_trace(base), ["a"]) == [], (
        "a serial trace must still be accepted"
    )


def test_each_worker_writes_its_own_trace_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Workers never share a trace file, so concurrent writes cannot collide."""
    monkeypatch.setenv("ADMISSION_TRANSITION_TRACE", str(tmp_path / "trace.json"))
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw3")

    assert trace_path() == tmp_path / "trace.json.gw3", (
        "a worker must append its id to the trace name"
    )


PASSED = {"setup": "passed", "call": "passed", "teardown": "passed"}


def test_a_node_that_passed_every_phase_has_no_problem() -> None:
    """A passed setup, call and teardown report nothing."""
    assert not node_problems(["a"], {"a": PASSED}), "a passing node is accepted"


def test_a_node_with_no_outcomes_was_never_collected() -> None:
    """A designated node that reported nothing is named as never collected."""
    assert node_problems(["a"], {}) == ["a: never collected"], (
        "an absent node must be reported"
    )


@pytest.mark.parametrize("call", ["failed", "skipped", "xfailed"])
def test_a_node_whose_call_did_not_pass_is_a_problem(call: str) -> None:
    """Only a passed call counts, whatever else the phases did."""
    outcomes = {"a": {**PASSED, "call": call}}

    assert node_problems(["a"], outcomes) == [f"a: call was {call}"], (
        f"a {call} call must be reported by its outcome"
    )


def test_a_node_with_no_call_phase_reports_it_missing() -> None:
    """A node that set up but never called is a problem."""
    outcomes = {"a": {"setup": "passed"}}

    assert node_problems(["a"], outcomes) == ["a: call was missing"], (
        "a missing call phase must be reported"
    )


@pytest.mark.parametrize("phase", ["setup", "teardown"])
def test_a_failed_setup_or_teardown_is_a_problem(phase: str) -> None:
    """A passing call does not excuse a failed setup or teardown."""
    outcomes = {"a": {**PASSED, phase: "failed"}}

    assert node_problems(["a"], outcomes) == [f"a: {phase} failed"], (
        f"a failed {phase} must be reported"
    )


def _write_partitioned(
    base: Path, examples: list[dict[str, object]], owners: list[int]
) -> None:
    """Write *examples* to the controller file and worker files by owner.

    Owner 0, and any example past the end of *owners*, belongs to the
    controller; owner ``n`` writes ``<base>.gwn``.
    """
    parts: dict[int, list[dict[str, object]]] = {}
    padded = [*owners, *[0] * len(examples)]
    for example, owner in zip(examples, padded, strict=False):
        parts.setdefault(owner, []).append(example)
    _write(base, parts.pop(0, []))
    for owner, part in parts.items():
        _write(base.with_name(f"{base.name}.gw{owner}"), part)


NODE_EXAMPLES = st.builds(
    lambda node: {"kind": "node", "node": node, "completed": True},
    st.sampled_from(["a", "b", "c", "d"]),
)
GENERATED_EXAMPLES = st.builds(
    lambda transitions: {
        "kind": "generated",
        "completed": True,
        "transitions": transitions,
    },
    st.lists(st.integers(), max_size=4),
)
EXAMPLES = st.lists(st.one_of(NODE_EXAMPLES, GENERATED_EXAMPLES), max_size=12)


@given(
    examples=EXAMPLES,
    owners=st.lists(st.integers(min_value=0, max_value=3), max_size=12),
    required=st.lists(st.sampled_from(["a", "b", "c", "d", "e"]), max_size=5),
)
@settings(max_examples=100, deadline=None)
def test_partitioning_a_trace_across_workers_never_changes_the_verdict(
    examples: list[dict[str, object]], owners: list[int], required: list[str]
) -> None:
    """However the examples are split across worker files, the merge is the same.

    Each example goes to the controller (owner 0) or to worker ``gw<owner>``;
    the merged trace must count and name exactly what one serial trace holds.
    """
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        serial = root / "serial" / "trace.json"
        split = root / "split" / "trace.json"
        for path in (serial, split):
            path.parent.mkdir()
        _write(serial, examples)
        _write_partitioned(split, examples, owners)

        merged = load_aggregate_trace(split)
        expected = load_aggregate_trace(serial)

        assert merged["completed_generated"] == expected["completed_generated"], (
            "generated examples must sum to the serial count"
        )
        assert merged["transition_count"] == expected["transition_count"], (
            "transitions must sum to the serial count"
        )
        assert missing_node_evidence(merged, required) == missing_node_evidence(
            expected, required
        ), "the missing-node verdict must not depend on the partition"
