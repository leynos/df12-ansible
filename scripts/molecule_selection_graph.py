"""Build the Molecule scenario dependency graph from the repository itself.

Nothing here is handwritten. The scenario list and each scenario's role and
scenario directory come from the ``Makefile`` targets the runner executes; what
a scenario depends on is then read from the files it owns:

* roles named by ``include_role``, ``import_role``, ``roles:``, ``role:`` and
  ``meta`` dependencies, followed transitively;
* the repository's own Ansible modules and filter plugins, recognised by name
  in the task keys and filter expressions of those files, and the
  ``module_utils`` their Python imports reach;
* repository paths the files name (``ansible/...``, ``tests/...``), and the
  tests a Make recipe runs together with the local modules they import.

The result is a set of path prefixes per scenario. Anything the graph cannot
see is the caller's concern: :mod:`molecule_selection_policy` treats a path
nobody claims as a reason to run everything.
"""

from __future__ import annotations

import dataclasses as dc
import re
import typing as typ

from molecule_selection_index import (
    Index,
    ReadError,
    files_under,
    filter_index,
    module_index,
    read_text,
    role_index,
)
from molecule_selection_python import pytest_context, test_prefixes
from molecule_selection_walk import Walk

if typ.TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "Graph",
    "GraphError",
    "Scenario",
    "build_graph",
    "parse_scenarios",
    "role_dependants",
]

SCENARIO_LIST: typ.Final = "MOLECULE_SCENARIO_TARGETS"
_TEST_RECIPE: typ.Final = re.compile(r"\btests/[\w./-]+\.py\b")
_ROLE_DIR: typ.Final = re.compile(r"role_dir=\"(?:\$\(CURDIR\)/)?([^\"]+)\"")
_CD: typ.Final = re.compile(r"\bcd\s+(\S+)")
_SCENARIO_FLAG: typ.Final = re.compile(r"\s-s\s+(\S+)")


class GraphError(RuntimeError):
    """The scenario list, a recipe or a file the graph reads cannot be understood.

    The message names the file or target at fault.
    """


@dc.dataclass(frozen=True, slots=True)
class Scenario:
    """One ``molecule-scenario-*`` target and where its inputs live.

    Parameters
    ----------
    target
        The Make target name, as the runner is given it.
    role_dir
        Repository-relative directory of the role under test.
    scenario
        Molecule scenario directory name under ``<role_dir>/molecule``.
    tests
        Repository-relative pytest files the recipe runs besides Molecule.
    """

    target: str
    role_dir: str
    scenario: str
    tests: tuple[str, ...] = ()


@dc.dataclass(frozen=True, slots=True)
class Graph:
    """Per-scenario input prefixes and the roles each scenario reaches."""

    scenarios: tuple[Scenario, ...]
    inputs: dict[str, frozenset[str]]
    roles: dict[str, frozenset[str]]
    known_roles: frozenset[str] = frozenset()
    known_plugins: frozenset[str] = frozenset()

    def claimed_by(self, path: str) -> frozenset[str]:
        """Return the scenario targets whose inputs include *path*.

        Returns
        -------
        frozenset[str]
        """
        return frozenset(
            target
            for target, prefixes in self.inputs.items()
            if any(path == p or path.startswith(p.rstrip("/") + "/") for p in prefixes)
        )

    def reached_roles(self) -> frozenset[str]:
        """Return the role directories at least one scenario reaches.

        Returns
        -------
        frozenset[str]
        """
        return frozenset(role for reached in self.roles.values() for role in reached)


def _recipe(text: str, target: str) -> str:
    """Return the indented recipe lines of *target*.

    Returns
    -------
    str

    Raises
    ------
    GraphError
        Raised when the Makefile defines no such target.
    """
    match = re.search(
        rf"^{re.escape(target)}:[^\n]*\n((?:\t[^\n]*\n|#[^\n]*\n)+)", text, re.MULTILINE
    )
    if match is None:
        message = f"Makefile defines no recipe for {target}"
        raise GraphError(message)
    return match.group(1)


def _target_names(text: str) -> list[str]:
    """Return the target names listed under ``MOLECULE_SCENARIO_TARGETS``.

    Returns
    -------
    list[str]

    Raises
    ------
    GraphError
        Raised when the list is absent or empty.
    """
    match = re.search(
        rf"^{SCENARIO_LIST} = \\\n((?:\t\S+(?: \\)?\n)+)", text, re.MULTILINE
    )
    listed = [] if match is None else match.group(1).replace("\\", " ").split()
    # A `$(SITE_...)` hook entry stands for the private layer's scenarios, which
    # the public Makefile (the only file the gate reads) does not define.
    names = [name for name in listed if not name.startswith("$(")]
    if not names:
        message = f"Makefile declares no {SCENARIO_LIST}"
        raise GraphError(message)
    return names


def parse_scenarios(makefile: str) -> tuple[Scenario, ...]:
    """Read every scenario target and its role, scenario and tests.

    Parameters
    ----------
    makefile
        The text of the repository ``Makefile``.

    Returns
    -------
    tuple[Scenario, ...]

    Raises
    ------
    GraphError
        Raised when a target's recipe names no role directory or scenario.
    """
    scenarios: list[Scenario] = []
    for target in _target_names(makefile):
        body = _recipe(makefile, target)
        role = _ROLE_DIR.search(body) or _CD.search(body)
        flag = _SCENARIO_FLAG.search(body)
        if role is None or flag is None:
            message = f"cannot read the role directory and scenario of {target}"
            raise GraphError(message)
        scenarios.append(
            Scenario(
                target=target,
                role_dir=role.group(1).strip('"'),
                scenario=flag.group(1),
                tests=tuple(dict.fromkeys(_TEST_RECIPE.findall(body))),
            )
        )
    return tuple(scenarios)


def build_graph(root: Path) -> Graph:
    """Build the dependency graph for the repository at *root*.

    Parameters
    ----------
    root
        The repository checkout.

    Returns
    -------
    Graph

    Raises
    ------
    GraphError
        Raised when the Makefile cannot be understood or a file the graph
        reads cannot be read or parsed; the message names it.
    """
    try:
        return _build(root)
    except ReadError as exc:
        raise GraphError(str(exc)) from exc


def _build(root: Path) -> Graph:
    """Build the graph, letting file read failures surface as ``ReadError``.

    Returns
    -------
    Graph
    """
    scenarios = parse_scenarios(read_text(root / "Makefile"))
    index = Index(
        root=root,
        roles=role_index(root),
        modules=module_index(root),
        filters=filter_index(root),
    )
    walks = {s.target: _walk_scenario(root, index, s) for s in scenarios}
    return Graph(
        scenarios=scenarios,
        inputs={target: frozenset(walk.prefixes) for target, walk in walks.items()},
        roles={target: frozenset(walk.roles) for target, walk in walks.items()},
        known_roles=frozenset(index.roles.values()),
        known_plugins=frozenset(_plugin_files(index)),
    )


def _walk_scenario(root: Path, index: Index, scenario: Scenario) -> Walk:
    """Walk everything one scenario depends on.

    Returns
    -------
    _Walk
    """
    walk = Walk(index)
    walk.add_role(scenario.role_dir, scenario.scenario)
    walk.add_prefixes(test_prefixes(root, scenario.tests))
    if scenario.tests:
        walk.add_prefixes(pytest_context(root))
    walk.add_prefixes(_sibling_scenarios(root, scenario, walk.prefixes))
    return walk


def _plugin_files(index: Index) -> set[str]:
    """Return every module, filter and ``module_utils`` file in the repository.

    Returns
    -------
    set[str]

    Returns
    -------
    set[str]
    """
    files = {f for found in index.modules.values() for f in found}
    files.update(index.filters.values())
    for utils in index.root.glob(
        "ansible/ansible_collections/*/*/plugins/module_utils"
    ):
        files.update(p.relative_to(index.root).as_posix() for p in utils.rglob("*.py"))
    return files


def _sibling_scenarios(root: Path, scenario: Scenario, owned: set[str]) -> set[str]:
    """Return sibling scenario directories this scenario's files point at.

    A scenario that reads ``../rocky10/files`` depends on the sibling, so a
    textual mention of a sibling scenario name inside the owned files adds it.

    Returns
    -------
    set[str]
    """
    siblings = _sibling_names(root, scenario)
    texts = [read_text(p) for prefix in owned for p in files_under(root, prefix)]
    return {
        f"{scenario.role_dir}/molecule/{name}"
        for text in texts
        for name in siblings
        if re.search(rf"(?<![\w-]){re.escape(name)}/", text)
    }


def _sibling_names(root: Path, scenario: Scenario) -> list[str]:
    """Return the names of the other scenario directories of the same role.

    Returns
    -------
    list[str]
    """
    molecule = root / scenario.role_dir / "molecule"
    if not molecule.is_dir():
        return []
    return [
        d.name for d in molecule.iterdir() if d.is_dir() and d.name != scenario.scenario
    ]


def role_dependants(graph: Graph) -> dict[str, tuple[str, ...]]:
    """Invert the graph: map each role directory to its dependent scenarios.

    Parameters
    ----------
    graph
        A built graph.

    Returns
    -------
    dict[str, tuple[str, ...]]
        Role directory to the scenario targets that reach it, sorted.

    Returns
    -------
    dict[str, tuple[str, ...]]
    """
    table: dict[str, set[str]] = {}
    for target, role_dirs in graph.roles.items():
        for role_dir in role_dirs:
            table.setdefault(role_dir, set()).add(target)
    return {role: tuple(sorted(targets)) for role, targets in sorted(table.items())}
