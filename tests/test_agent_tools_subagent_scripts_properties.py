"""Property tests for the checks on the manifest's subagent scripts.

The expressions under test are read from
``tasks/subagent_scripts_check.yml`` and evaluated by the class that
``ansible.builtin.assert`` uses, so these tests decide nothing for the role.
"""

from __future__ import annotations

import posixpath
import re
import typing as typ

from ansible.parsing.dataloader import DataLoader
from ansible.playbook.conditional import Conditional
from ansible.template import Templar
from conftest import AGENT_TOOLS_TASKS
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module

if typ.TYPE_CHECKING:
    from pathlib import Path

CHECK_TASKS: typ.Final = AGENT_TOOLS_TASKS.parent / "subagent_scripts_check.yml"
CONTAINMENT_TASKS: typ.Final = (
    AGENT_TOOLS_TASKS.parent / "subagent_scripts_containment.yml"
)
NAME: typ.Final = re.compile(r"[a-z][a-z0-9-]*")
NAMES: typ.Final = st.one_of(
    st.from_regex(NAME, fullmatch=True),
    st.text(alphabet="ab09-_./A \n", max_size=6),
    st.text(max_size=8),
)


def _holds(
    task_name: str, variables: dict[str, object], tasks: Path = CHECK_TASKS
) -> bool:
    """Evaluate a named assert task's conditions as the role would."""
    task = find_yaml_task(load_yaml_tasks(tasks), task_name)
    loader = DataLoader()
    templar = Templar(loader=loader, variables=variables)
    arguments = task_module(task, "ansible.builtin.assert")
    for expression in typ.cast("list[str]", arguments["that"]):
        condition = Conditional(loader=loader)
        condition.when = [expression]
        if not condition.evaluate_conditional(templar, variables):
            return False
    return True


def _accepts(entry: dict[str, object]) -> bool:
    """Ask the role's entry assertion about one manifest entry."""
    return _holds(
        "Assert each declared subagent script is well formed", {"item": entry}
    )


@settings(max_examples=200, deadline=None)
@given(name=NAMES)
def test_only_whole_matches_of_the_pattern_are_names(name: str) -> None:
    """A name is accepted exactly when the whole of it matches the pattern."""
    assert _accepts({"name": name}) is bool(NAME.fullmatch(name)), (
        f"wrong verdict on the name {name!r}"
    )


@settings(max_examples=100, deadline=None)
@given(
    kind=st.sampled_from(["executable", "library", "binary", "", "Library"]),
    state=st.sampled_from(["present", "absent", "gone", "", "Present"]),
)
def test_only_the_listed_kinds_and_states_pass(kind: str, state: str) -> None:
    """``kind`` and ``state`` are closed sets."""
    allowed = kind in {"executable", "library"} and state in {"present", "absent"}

    assert _accepts({"name": "a", "kind": kind, "state": state}) is allowed, (
        f"wrong verdict on kind {kind!r} and state {state!r}"
    )


@settings(max_examples=100, deadline=None)
@given(names=st.lists(st.sampled_from(["a", "b", "c", "d", "e"]), max_size=6))
def test_duplicate_names_never_pass(names: list[str]) -> None:
    """A script may be declared only once, whatever its state."""
    declared = [{"name": name} for name in names]

    holds = _holds(
        "Assert the declared subagent script names are unique",
        {"agent_tools_subagent_scripts_declared": declared},
    )

    assert holds is (len(set(names)) == len(names)), f"wrong verdict on {names}"


SEGMENTS: typ.Final = st.lists(
    st.sampled_from(["co", "co-other", "agents", "scripts", "x"]),
    min_size=1,
    max_size=4,
)


@settings(max_examples=200, deadline=None)
@given(root=SEGMENTS, source=SEGMENTS)
def test_a_resolved_source_must_lie_below_the_resolved_root(
    root: list[str], source: list[str]
) -> None:
    """A sibling that merely shares the root's prefix is outside it."""
    root_path, source_path = "/" + "/".join(root), "/" + "/".join(source)
    below = source_path != root_path and (
        posixpath.commonpath([root_path, source_path]) == root_path
    )

    holds = _holds(
        "Assert every subagent script source lies inside the helper checkout",
        {"result": {"stdout_lines": [root_path, source_path]}},
        CONTAINMENT_TASKS,
    )

    assert holds is below, f"wrong verdict: {source_path} under {root_path}"
