"""The Molecule gate condition runs for every selection but an empty one.

The selector reports ``mode=all`` with ``count=0`` when it falls back to the
whole suite, so a condition on the count alone would skip the gate exactly when
the selection failed.
"""

from __future__ import annotations

import pytest
from test_ci_gate_step_contract import MOLECULE_GATE_CONDITION


def _gate_runs(condition: str, outputs: dict[str, str]) -> bool:
    """Evaluate a ``||`` chain of ``needs.select.outputs.<name> ==|!= '<v>'`` clauses."""
    for clause in condition.split(" || "):
        name, operator, literal = clause.split()
        actual = outputs[name.rsplit(".", 1)[1]]
        if (actual == literal.strip("'")) == (operator == "=="):
            return True
    return False


@pytest.mark.parametrize(
    ("outputs", "runs"),
    [
        ({"mode": "all", "count": "0"}, True),
        ({"mode": "all", "count": "27"}, True),
        ({"mode": "subset", "count": "2"}, True),
        ({"mode": "none", "count": "0"}, False),
    ],
)
def test_the_gate_runs_for_every_selection_but_an_empty_one(
    outputs: dict[str, str], *, runs: bool
) -> None:
    """A fallback to the whole suite reports no targets yet must still run."""
    assert _gate_runs(MOLECULE_GATE_CONDITION, outputs) is runs, (
        f"selection outputs {outputs} must {'run' if runs else 'skip'} the gate"
    )
