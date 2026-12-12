"""Read the CodeGraph parser scenario and evaluate the checks it runs.

``quota_parser.yml`` keeps the expected verdicts and the comparison with the
role's size-form grammar in the play, and the suite that holds it to that
contract has to read both. This module is the reading and evaluation layer:
the parsed playbooks, the parser play's case vector, and the results of the
play's own Jinja expressions. The test module states what the scenario must
keep true; nothing here restates an expectation of its own.
"""

from __future__ import annotations

import typing as typ

import yaml
from codegraph_daemon_expression_utils import evaluate, expression_text
from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    import collections.abc as cabc

SCENARIO = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools"
    "/molecule/rocky10-codegraph-daemon"
)
MODULE = SCENARIO / "library/codegraph_quota_parser_info.py"

# The role validates one expression per memory directive. The parser probe
# sends the same directive names, so a case is compared against the expression
# that guards the directive it actually asks the parser about.
MEMORY_VARIABLES = {
    "MemoryHigh": "agent_tools_codegraph_daemon_memory_high",
    "MemoryMax": "agent_tools_codegraph_daemon_memory_max",
    "MemorySwapMax": "agent_tools_codegraph_daemon_memory_swap_max",
}


def _load(name: str) -> object:
    """Load one YAML document from the disposable scenario."""
    return yaml.safe_load((SCENARIO / name).read_text(encoding="utf-8"))


def _mapping(value: object, what: str) -> dict[str, object]:
    """Return *value* as a YAML mapping, naming *what* when it is not one.

    Returns
    -------
    dict[str, object]
        The same mapping, with its values left untyped for the callers that
        narrow the fields they read.
    """
    assert isinstance(value, dict), f"{what} must be a mapping, got {value!r}"
    return typ.cast("dict[str, object]", value)


def _scenario_play(name: str) -> list[dict[str, object]]:
    """Return a scenario playbook as parsed plays.

    Returns
    -------
    list[dict[str, object]]
        The plays in file order.
    """
    plays = _load(name)
    assert isinstance(plays, list), f"{name} plays must be a sequence, got {plays!r}"
    return [_mapping(play, f"{name} play {index}") for index, play in enumerate(plays)]


def _scenario_config() -> dict[str, object]:
    """Return the scenario's Molecule configuration.

    Returns
    -------
    dict[str, object]
        The parsed ``molecule.yml`` without its leading document marker.
    """
    return _mapping(_load("molecule.yml"), "molecule.yml")


def _parser_play() -> dict[str, object]:
    """Return the single block task that owns every parser case.

    Returns
    -------
    dict[str, object]
        The parsed top-level task, whose ``vars`` hold the case vector and its
        expected verdicts and whose ``block`` holds the observations.
    """
    parser = _scenario_play("quota_parser.yml")
    assert len(parser) == 1, parser
    play = parser[0]
    assert isinstance(play.get("block"), list), play
    return play


def _parser_block() -> list[dict[str, object]]:
    """Return the tasks of the block that owns the parser observation.

    Returns
    -------
    list[dict[str, object]]
        The block's tasks in document order.
    """
    return typ.cast("list[dict[str, object]]", _parser_play()["block"])


def _parser_inputs() -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Return the requested cases and the expected verdicts, in order.

    Returns
    -------
    tuple[list[dict[str, object]], list[dict[str, object]]]
        The module's case vector and the play's own verdict table.
    """
    variables = typ.cast("dict[str, object]", _parser_play()["vars"])
    cases = typ.cast(
        "list[dict[str, object]]", variables["agent_tools_quota_parser_cases"]
    )
    expected = typ.cast(
        "list[dict[str, object]]", variables["agent_tools_quota_parser_expected"]
    )
    return cases, expected


def _parser_task(name: str) -> dict[str, object]:
    """Return the one parser task carrying *name*.

    Returns
    -------
    dict[str, object]
        The parsed task.
    """
    matches = [task for task in _parser_block() if task.get("name") == name]
    assert len(matches) == 1, f"expected one task named {name!r}, got {matches}"
    return matches[0]


def _directives(case: dict[str, object]) -> list[dict[str, object]]:
    """Return the directives one case submits, in order."""
    return typ.cast("list[dict[str, object]]", case["directives"])


def _directive_names(case: dict[str, object]) -> list[str]:
    """Return the directive names one case submits, in order."""
    return [typ.cast("str", directive["name"]) for directive in _directives(case)]


def _single_value(case: dict[str, object]) -> str:
    """Return the value every directive of one case carries."""
    values = {typ.cast("str", directive["value"]) for directive in _directives(case)}
    assert len(values) == 1, f"{case['id']} must carry one value for the whole case"
    return values.pop()


def _walk_tasks(
    tasks: list[dict[str, object]], path: str = "tasks"
) -> cabc.Iterator[tuple[dict[str, object], str]]:
    """Yield every task, including those nested in a task section.

    Yields
    ------
    tuple[dict[str, object], str]
        The task and a readable path, so a failure names where it sits.
    """
    for index, task in enumerate(tasks):
        where = f"{path}[{index}]"
        yield task, where
        for section in ("block", "rescue", "always"):
            nested = task.get(section)
            if isinstance(nested, list):
                yield from _walk_tasks(
                    typ.cast("list[dict[str, object]]", nested),
                    f"{where}.{section}",
                )


def _host_bound_tasks(tasks: list[dict[str, object]]) -> list[str]:
    """Return the paths of tasks that run away from the managed platform.

    Returns
    -------
    list[str]
        The path of every task, at any depth, carrying ``delegate_to`` or
        ``local_action``, or forcing a local connection.
    """
    host_keys = ("delegate_to", "local_action")
    return [
        where
        for task, where in _walk_tasks(tasks)
        if any(key in task for key in host_keys) or task.get("connection") == "local"
    ]


def _verdict(
    task: dict[str, object],
    observation: cabc.Mapping[str, object],
    expected: cabc.Mapping[str, object],
) -> bool:
    """Return whether the play's own assertions accept *observation*.

    Returns
    -------
    bool
        Whether every expression in the play's ``that`` list holds.
    """
    variables = typ.cast("dict[str, object]", task["vars"])
    dropped = evaluate(expression_text(variables["dropped"]), item=observation)
    assertions = typ.cast("dict[str, object]", task["ansible.builtin.assert"])
    return all(
        evaluate(
            expression_text(expression),
            expected=expected,
            item=observation,
            dropped=dropped,
        )
        for expression in typ.cast("list[str]", assertions["that"])
    )
