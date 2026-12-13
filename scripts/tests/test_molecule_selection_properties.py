"""Generated change sets that hold the selection invariants for any order.

The example tests pin what a handful of paths select; these pin what every
change set must select. The invariants carry the safety argument: shared
infrastructure and unrecognised paths run everything wherever they appear, and
a set of claimed paths selects the same scenarios in Makefile order however it
is ordered.
"""

from __future__ import annotations

from pathlib import Path

import molecule_selection_graph as graph_module
import molecule_selection_policy as policy
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from molecule_selection_repo import makefile, role

USER = "ansible/ansible_collections/df12/workstation/roles/user"
SYSTEM = "ansible/ansible_collections/df12/workstation/roles/system"
TARGETS = ("molecule-scenario-user-rocky10", "molecule-scenario-system-rocky10")
CLAIMED = {
    f"{USER}/tasks/main.yml": {TARGETS[0]},
    f"{SYSTEM}/tasks/main.yml": {TARGETS[1]},
    f"{USER}/molecule/rocky10/converge.yml": {TARGETS[0]},
}
SHARED = st.sampled_from([
    "Makefile",
    ".github/workflows/molecule.yml",
    ".github/actions/setup/action.yml",
    "scripts/molecule_scenario_scheduler.py",
    "tools/molecule/pyproject.toml",
    "ansible/ansible.cfg",
    ".python-version",
])
UNRECOGNISED = st.from_regex(r"unknown/[a-z0-9]{1,8}\.cfg", fullmatch=True)
IGNORED = st.sampled_from(["docs/guide.md", "README.md", "tests/test_x.py"])
CLAIMED_PATHS = st.sampled_from(sorted(CLAIMED))
ANY_BENIGN = st.lists(st.one_of(CLAIMED_PATHS, IGNORED), max_size=6)
ROLE_DIRS = st.sampled_from([f"ansible/roles/r{n}" for n in range(5)])
TARGET_NAMES = st.sampled_from([f"molecule-scenario-t{n}" for n in range(5)])


@pytest.fixture(name="graph", scope="module")
def graph_fixture(tmp_path_factory: pytest.TempPathFactory) -> graph_module.Graph:
    """Return the graph of a two-scenario repository, built once."""
    root: Path = tmp_path_factory.mktemp("selection")
    role(root, USER)
    role(root, SYSTEM)
    makefile(
        root,
        {"user-rocky10": (USER, "rocky10"), "system-rocky10": (SYSTEM, "rocky10")},
    )
    return graph_module.build_graph(root)


def _insert(paths: list[str], extra: str, position: int) -> list[str]:
    """Return *paths* with *extra* inserted at a generated position."""
    at = position % (len(paths) + 1)
    return [*paths[:at], extra, *paths[at:]]


@given(others=ANY_BENIGN, shared=SHARED, position=st.integers(min_value=0))
@settings(max_examples=100, deadline=None)
def test_shared_infrastructure_runs_everything_wherever_it_appears(
    graph: graph_module.Graph, others: list[str], shared: str, position: int
) -> None:
    """One shared-infrastructure path forces the whole suite, in any order."""
    result = policy.select(_insert(others, shared, position), graph)
    assert result.run_all, f"{shared} must run everything"
    assert result.targets == TARGETS, "every scenario, in Makefile order"


@given(others=ANY_BENIGN, unknown=UNRECOGNISED, position=st.integers(min_value=0))
@settings(max_examples=100, deadline=None)
def test_an_unrecognised_path_runs_everything_wherever_it_appears(
    graph: graph_module.Graph, others: list[str], unknown: str, position: int
) -> None:
    """One unrecognised path forces the whole suite, in any order."""
    result = policy.select(_insert(others, unknown, position), graph)
    assert result.run_all, f"{unknown} must not be skipped"


@given(paths=st.lists(CLAIMED_PATHS, min_size=1, max_size=6), data=st.data())
@settings(max_examples=100, deadline=None)
def test_claimed_paths_select_the_same_targets_in_makefile_order(
    graph: graph_module.Graph, paths: list[str], data: st.DataObject
) -> None:
    """Claimed paths select their scenarios whatever their order."""
    shuffled = data.draw(st.permutations(paths))
    first = policy.select(paths, graph)
    second = policy.select(shuffled, graph)
    expected = tuple(t for t in TARGETS if any(t in CLAIMED[p] for p in paths))
    assert first.targets == second.targets == expected, "order never matters"
    assert not first.run_all, "claimed paths alone select a subset"


@given(
    roles=st.dictionaries(
        TARGET_NAMES, st.frozensets(ROLE_DIRS, max_size=4), max_size=5
    )
)
@settings(max_examples=100, deadline=None)
def test_role_dependants_inverts_the_scenario_to_role_map(
    roles: dict[str, frozenset[str]],
) -> None:
    """A scenario is listed under exactly the roles it reaches."""
    graph = graph_module.Graph(scenarios=(), inputs={}, roles=roles)
    table = graph_module.role_dependants(graph)
    for target, reached in roles.items():
        assert {r for r, ts in table.items() if target in ts} == set(reached), (
            f"{target} is listed under every role it reaches and no other"
        )
    assert all(ts == tuple(sorted(ts)) for ts in table.values()), "sorted dependants"


@given(
    inputs=st.dictionaries(
        TARGET_NAMES,
        st.frozensets(st.sampled_from(["a", "a/b", "c/d.yml"]), max_size=3),
        max_size=4,
    ),
    path=st.sampled_from(["a", "a/b", "a/b/c", "a/bc", "c/d.yml", "c/d.yml/x", "z"]),
)
@settings(max_examples=100, deadline=None)
def test_a_path_is_claimed_by_the_scenarios_whose_prefixes_contain_it(
    inputs: dict[str, frozenset[str]], path: str
) -> None:
    """``claimed_by`` matches whole path segments, never partial names."""
    graph = graph_module.Graph(scenarios=(), inputs=inputs, roles={})

    def contains(prefix: str) -> bool:
        """Report whether *prefix* is *path* or one of its parent directories."""
        return path == prefix or path.startswith(f"{prefix}/")

    expected = {t for t, prefixes in inputs.items() if any(map(contains, prefixes))}
    assert graph.claimed_by(path) == expected, f"{path} is claimed per segment"
