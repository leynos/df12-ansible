"""Default-gate checks for the admission transition harness guards.

The real-role suite exercises the harness end to end. This focused case proves
the mutation guard rejects a target outside the copied task and handler trees
before it can write through the production `templates` symlink.
"""

from __future__ import annotations

import pytest
from admission_transition_harness import transition_example
from admission_transition_state import IsolationPreflightError
from admission_transition_types import Mutation


def _append_line(text: str) -> str:
    """Return the text with one appended line."""
    return text + "\n"


@pytest.mark.parametrize(
    ("relative", "message"),
    [
        ("templates/supervisor.toml.j2", "outside tasks/ and handlers/"),
        ("tasks/main.yml", "generated wrapper"),
        ("tasks/./main.yml", "generated wrapper"),
    ],
    ids=["template", "generated-wrapper", "equivalent-wrapper-spelling"],
)
def test_a_mutation_outside_the_copied_trees_is_rejected(
    relative: str, message: str
) -> None:
    """A template or generated-wrapper mutation cannot reach production."""
    mutation = Mutation((relative,), _append_line)

    with (
        pytest.raises(IsolationPreflightError, match=message),
        transition_example("guard", mutation=mutation),
    ):
        pytest.fail("the mutation guard must fail before any converge")
