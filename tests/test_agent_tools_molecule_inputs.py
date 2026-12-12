"""Hold the ``agent_tools`` Molecule scenarios to the role's own inputs.

The role reads only ``agent_tools_``-prefixed variables (RFC 0003 section
5.7). A scenario that still hands an entry point a site variable such as
``owner_user`` passes every static gate and fails only inside the container,
at argument validation, an hour into the suite. These tests catch that from
the parsed scenario files.
"""

from __future__ import annotations

import collections.abc as cabc
import typing as typ
from pathlib import Path

import pytest
import yaml

REPO_ROOT: typ.Final = Path(__file__).resolve().parents[1]
SCENARIOS: typ.Final = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule"
)
ROLE_PREFIX: typ.Final = "agent_tools_"
INCLUDE_KEYS: typ.Final = frozenset({
    "ansible.builtin.include_role",
    "ansible.builtin.import_role",
    "include_role",
    "import_role",
})


def _mappings(node: object) -> cabc.Iterator[dict[str, object]]:
    """Yield every mapping nested anywhere inside parsed YAML."""
    match node:
        case dict():
            yield node
            for value in node.values():
                yield from _mappings(value)
        case list():
            for item in node:
                yield from _mappings(item)
        case _:
            return


def foreign_role_inputs(document: object) -> list[str]:
    """Return variables a role include passes that are not the role's own.

    Parameters
    ----------
    document
        Parsed YAML: a playbook, a task list, or any nesting of the two.

    Returns
    -------
    list[str]
        The ``vars`` keys of every ``include_role`` or ``import_role`` task
        that do not start with ``agent_tools_``, in document order.

    Examples
    --------
    >>> task = {"ansible.builtin.include_role": {"name": "x"},
    ...         "vars": {"owner_user": "alice", "agent_tools_user": "alice"}}
    >>> foreign_role_inputs([task])
    ['owner_user']
    """
    return [
        str(name)
        for mapping in _mappings(document)
        if INCLUDE_KEYS & mapping.keys()
        for name in _task_vars(mapping)
        if not str(name).startswith(ROLE_PREFIX)
    ]


def _task_vars(task: dict[str, object]) -> dict[str, object]:
    """Return a task's ``vars`` mapping, or an empty one."""
    task_vars = task.get("vars")
    return task_vars if isinstance(task_vars, dict) else {}


def _scenario_files() -> list[Path]:
    """Return every YAML file under the role's Molecule scenarios."""
    return sorted(SCENARIOS.rglob("*.yml"))


def test_the_scan_sees_the_scenario_files() -> None:
    """The scan must cover both scenarios, or the contract is vacuous."""
    names = {path.relative_to(SCENARIOS).parts[0] for path in _scenario_files()}
    assert {"rocky10", "rocky10-codegraph-daemon"} <= names, (
        f"expected both agent_tools scenarios under {SCENARIOS}, found {sorted(names)}"
    )


@pytest.mark.parametrize(
    "path",
    _scenario_files(),
    ids=lambda path: str(path.relative_to(SCENARIOS)),
)
def test_role_includes_pass_only_role_inputs(path: Path) -> None:
    """Every role include in a scenario passes only ``agent_tools_`` inputs."""
    documents = list(yaml.safe_load_all(path.read_text(encoding="utf-8")))
    foreign = foreign_role_inputs(documents)
    assert not foreign, (
        f"{path.relative_to(REPO_ROOT)} passes {foreign} to a role include; "
        f"agent_tools reads only {ROLE_PREFIX}* variables, so the entry point "
        "would fail argument validation or ignore the value"
    )


@pytest.mark.parametrize(
    ("task_vars", "expected"),
    [
        ({"owner_user": "alice"}, ["owner_user"]),
        ({"agent_tools_user": "alice"}, []),
        (
            {"owner_home": "/home/alice", "agent_tools_home": "/home/alice"},
            ["owner_home"],
        ),
    ],
    ids=["site-variable", "role-input", "mixed"],
)
def test_the_scan_reports_foreign_inputs(
    task_vars: dict[str, str], expected: list[str]
) -> None:
    """A planted site variable is reported and a role input is not."""
    play = {
        "tasks": [
            {
                "block": [
                    {
                        "ansible.builtin.include_role": {"name": "agent_tools"},
                        "vars": task_vars,
                    }
                ]
            }
        ]
    }
    found = foreign_role_inputs([play])
    assert found == expected, f"expected {expected} for {task_vars}, found {found}"
