"""The harness must not drop a role task without saying so."""

from __future__ import annotations

import pytest
from agent_tools_subagent_scripts_harness import select_tasks


@pytest.mark.parametrize("copies", [0, 2], ids=["missing", "duplicated"])
def test_a_missing_or_duplicated_task_is_refused(copies: int) -> None:
    """A renamed or repeated role task fails the run that relies on it."""
    tasks: list[dict[str, object]] = [{"name": "kept"}]
    tasks += [{"name": "changed"}] * copies

    with pytest.raises(ValueError, match="changed"):
        select_tasks(tasks, frozenset({"kept", "changed"}))


def test_each_named_task_is_taken_in_order() -> None:
    """Tasks the harness does not name are left out."""
    tasks: list[dict[str, object]] = [{"name": "b"}, {"name": "other"}, {"name": "a"}]

    selected = select_tasks(tasks, frozenset({"a", "b"}))

    assert selected == [tasks[0], tasks[2]], "only the named tasks, in order"
