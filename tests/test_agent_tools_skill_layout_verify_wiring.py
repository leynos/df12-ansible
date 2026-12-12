"""Wiring contracts for the agent_tools Molecule skill layout verification.

The verifier must deliver the complete, independently expected matrix of
skills to exactly one read-only module call, then assert over the correlated
results. These tests render the playbook's own variables with Ansible's templar
and inspect the task graph, so a change to cardinality, grouping, or result
wiring fails here without a whole-playbook snapshot.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from agent_tools_skill_layout_expectations import RELATIVE_PAIRS
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from test_yaml_task_utils import load_yaml_tasks, play_tasks, task_module
from yaml_task_modules import iter_task_modules

REPO_ROOT = Path(__file__).resolve().parents[1]
VERIFY_PLAYBOOK = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10/verify.yml"
)

HOME = "/home/verify"
EXPECTED_PAIRS = [(f"{HOME}/{root}", name) for root, name in RELATIVE_PAIRS]
RETIRED_REGISTERS = frozenset({
    "agent_tools_installed_agent_skills",
    "agent_tools_installed_skill_markers",
})


def _verify_variables() -> dict[str, object]:
    """Return the verify play's variables with a fixed home directory.

    Returns
    -------
    dict
        The play's declared variables plus the gathered ``ansible_env``.
    """
    play = load_yaml_tasks(VERIFY_PLAYBOOK)[0]
    variables = play.get("vars")
    assert isinstance(variables, dict), "the verify play must declare variables"
    return {**typ.cast("dict[str, object]", variables), "ansible_env": {"HOME": HOME}}


def _render(expression: str) -> object:
    """Render one playbook variable expression the way Ansible would.

    Returns
    -------
    object
        The templated value, with nested templates fully resolved.
    """
    variables = _verify_variables()
    return Templar(loader=DataLoader(), variables=variables).template(expression)


def _module_tasks() -> list[tuple[str, dict[str, object]]]:
    """Return every ``(module, task)`` pair in the verifier.

    Returns
    -------
    list[tuple[str, dict]]
        Module name paired with its task mapping, in playbook order.
    """
    return list(iter_task_modules(play_tasks(VERIFY_PLAYBOOK)))


def test_rendered_groups_deliver_the_independent_target_matrix() -> None:
    """The five groups expand to every expected root and skill pair."""
    groups = typ.cast(
        "list[dict[str, object]]", _render("{{ verify_skill_layout_groups }}")
    )
    actual_pairs = [
        (typ.cast("str", group["root"]), name)
        for group in groups
        for name in typ.cast("list[str]", group["skills"])
    ]

    assert len(groups) == 5, "one group must cover each configured agent root"
    assert len({group["id"] for group in groups}) == 5, "group ids must be unique"
    assert actual_pairs == EXPECTED_PAIRS, (
        "the module must receive every independently expected skill target "
        "in agent and skill order"
    )
    assert len(actual_pairs) == len(set(actual_pairs)), "no target may repeat"
    assert len(actual_pairs) == 40, "the verifier must cover all forty targets"
    declared_count = sum(
        len(typ.cast("list[str]", group["skills"])) for group in groups
    )
    assert declared_count == len(EXPECTED_PAIRS), (
        "the groups must declare exactly the independently expected target total"
    )
    assert "verify_skill_targets" not in _verify_variables(), (
        "the retired product matrix must not survive beside the groups"
    )


def test_layout_module_runs_once_without_a_loop() -> None:
    """One non-looping module call receives the complete structured vector."""
    matches = [
        task
        for module, task in _module_tasks()
        if module == "df12.agent_configs.skill_layout_info"
    ]
    assert len(matches) == 1, (
        f"the verifier must invoke the layout module exactly once, found {len(matches)}"
    )
    task = matches[0]
    args = task_module(task, "df12.agent_configs.skill_layout_info")

    assert args["groups"] == "{{ verify_skill_layout_groups }}", (
        "the module call must receive the rendered group matrix"
    )
    assert task["register"] == "agent_tools_skill_layout", (
        "the module result must be registered for the assertions"
    )
    assert "changed_when" not in task, (
        "the module's own changed value must reach the assertions, not an override"
    )
    assert "loop" not in task, "the matrix must be delivered in one invocation"
    assert not any(key.startswith("with_") for key in task), (
        "the matrix must not be split across a legacy loop keyword"
    )


def test_no_skill_stat_probe_remains() -> None:
    """Neither per-target stat loop may survive in the verifier."""
    tasks = _module_tasks()
    registered = {task.get("register") for _module, task in tasks}
    stat_loops = [
        task.get("loop") for module, task in tasks if module == "ansible.builtin.stat"
    ]

    assert registered.isdisjoint(RETIRED_REGISTERS), (
        "the retired stat loops must not still register results"
    )
    assert all(
        loop is None or "skill" not in str(loop).lower() for loop in stat_loops
    ), "no stat task may loop over skill directories or markers"


def test_assertions_loop_over_the_single_registered_result() -> None:
    """Directory, marker, and completeness checks share one result."""
    by_name = {task.get("name"): task for task in play_tasks(VERIFY_PLAYBOOK)}

    complete = by_name[
        "Assert every expected skill target was observed without an error"
    ]
    complete_args = task_module(complete, "ansible.builtin.assert")
    complete_that = [
        " ".join(clause.split())
        for clause in typ.cast("list[str]", complete_args["that"])
    ]
    assert complete_that == [
        "not agent_tools_skill_layout.changed",
        "agent_tools_skill_layout.complete",
        (
            "agent_tools_skill_layout.targets | length == "
            "verify_skill_layout_groups | map(attribute='skills') "
            "| map('length') | sum"
        ),
    ], (
        "the completeness assertion must consume the module result, pin the "
        "module's own unchanged result, and pin the delivered target count to "
        "the total declared by the requested groups"
    )

    directory = by_name["Assert every configured skill directory is a real directory"]
    assert directory["loop"] == "{{ agent_tools_skill_layout.targets }}", (
        "directory assertions must loop over the correlated targets"
    )
    directory_args = task_module(directory, "ansible.builtin.assert")
    directory_that = [
        " ".join(clause.split())
        for clause in typ.cast("list[str]", directory_args["that"])
    ]
    assert directory_that == [
        "item.directory.state == 'present'",
        "item.directory.type == 'directory'",
    ], "directory assertions must pin the exact present-directory predicates"

    marker = by_name["Assert every installed skill has a regular SKILL.md marker"]
    assert marker["loop"] == "{{ agent_tools_skill_layout.targets }}", (
        "marker assertions must loop over the correlated targets"
    )
    marker_args = task_module(marker, "ansible.builtin.assert")
    marker_that = [
        " ".join(clause.split())
        for clause in typ.cast("list[str]", marker_args["that"])
    ]
    assert marker_that == [
        "item.marker.state == 'present'",
        "item.marker.type == 'file'",
    ], "marker assertions must pin the exact present-regular-file predicates"
