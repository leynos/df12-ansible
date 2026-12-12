"""Default-gate checks for the admission transition evidence rule.

A passing pytest report is not proof that a designated transition ran: a
test body that becomes a no-op still reports a passed call. The suite records
one node entry per completed case, and the plugin requires every designated
node to have one.
"""

from __future__ import annotations

import pytest
from admission_transition_evidence import missing_node_evidence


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
