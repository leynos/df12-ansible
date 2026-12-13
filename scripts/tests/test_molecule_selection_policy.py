"""Which scenarios a set of changed paths selects, and when everything runs.

The graph is built from a small repository, so each case reads as a sentence:
a role file selects its scenario, a README selects nothing, and a path nobody
recognises selects the whole suite.
"""

from __future__ import annotations

from pathlib import Path

import molecule_selection_graph as graph_module
import molecule_selection_policy as policy
import pytest
from molecule_selection_repo import makefile, role, write

USER = "ansible/ansible_collections/df12/workstation/roles/user"
SYSTEM = "ansible/ansible_collections/df12/workstation/roles/system"
LONELY = "ansible/roles/lonely"
USER_TARGET = "molecule-scenario-user-rocky10"
SYSTEM_TARGET = "molecule-scenario-system-rocky10"


@pytest.fixture(name="graph")
def graph_fixture(tmp_path: Path) -> graph_module.Graph:
    """Return the graph of a repository with two scenarios and a lonely role."""
    role(tmp_path, USER)
    role(tmp_path, SYSTEM)
    write(tmp_path, f"{LONELY}/tasks/main.yml")
    write(tmp_path, "ansible/ansible_collections/acme/tools/plugins/modules/idle.py")
    makefile(
        tmp_path,
        {"user-rocky10": (USER, "rocky10"), "system-rocky10": (SYSTEM, "rocky10")},
    )
    return graph_module.build_graph(tmp_path)


def test_a_role_file_selects_only_its_scenario(graph: graph_module.Graph) -> None:
    """Changing one role selects that role's scenario and no other."""
    result = policy.select([f"{USER}/tasks/main.yml"], graph)
    assert result.targets == (USER_TARGET,), "only the user scenario"
    assert not result.run_all, "a subset, not the suite"


def test_selection_keeps_makefile_order(graph: graph_module.Graph) -> None:
    """Targets come out in the Makefile's order whatever the change order."""
    result = policy.select(
        [f"{SYSTEM}/tasks/main.yml", f"{USER}/tasks/main.yml"], graph
    )
    assert result.targets == (USER_TARGET, SYSTEM_TARGET), "Makefile order"


@pytest.mark.parametrize(
    "path",
    [
        "docs/guide.md",
        "README.md",
        "tests/test_something.py",
        "scripts/tests/test_x.py",
        ".github/workflows/lint-test.yml",
        "typos.local.toml",
        "ansible/site.yml",
        "ansible/ansible_collections/acme/tools/tests/unit/test_x.py",
        f"{LONELY}/tasks/main.yml",
        "ansible/ansible_collections/acme/tools/plugins/modules/idle.py",
    ],
)
def test_documentation_and_unreached_files_select_nothing(
    graph: graph_module.Graph, path: str
) -> None:
    """Paths no scenario can run select no scenario."""
    result = policy.select([path], graph)
    assert (result.targets, result.run_all) == ((), False), f"{path} selects nothing"
    assert result.reason.startswith("no scenarios selected"), "the reason says so"


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/molecule.yml",
        "scripts/molecule_scenario_scheduler.py",
        "tools/molecule/pyproject.toml",
        "ansible/ansible.cfg",
        "ansible/requirements.yml",
        ".github/actions/setup/action.yml",
        ".python-version",
        ".tool-versions",
        "Makefile",
    ],
)
def test_shared_infrastructure_runs_everything(
    graph: graph_module.Graph, path: str
) -> None:
    """The harness, scheduler, workflow and pins run the whole suite."""
    result = policy.select([path], graph)
    assert result.run_all, f"{path} is shared infrastructure"
    assert result.targets == (USER_TARGET, SYSTEM_TARGET), "every scenario"


@pytest.mark.parametrize(
    "path", ["mystery.cfg", "ansible/newdir/file.yml", "Dockerfile"]
)
def test_an_unrecognised_path_runs_everything(
    graph: graph_module.Graph, path: str
) -> None:
    """Fail safe: a path nothing recognises selects all scenarios."""
    result = policy.select([path], graph)
    assert result.run_all, f"{path} must not be skipped"
    assert "not recognised" in result.reason, "the reason names the cause"


def test_one_unrecognised_path_overrides_a_subset(graph: graph_module.Graph) -> None:
    """A single unknown path anywhere in the change set selects everything."""
    result = policy.select([f"{USER}/tasks/main.yml", "mystery.cfg"], graph)
    assert result.run_all, "the unknown path wins over the claimed one"


def test_a_makefile_proved_irrelevant_is_skipped(graph: graph_module.Graph) -> None:
    """A Makefile whose gate commands are unchanged selects nothing by itself."""
    result = policy.select(["Makefile"], graph, makefile_affects_molecule=False)
    assert (result.targets, result.run_all) == ((), False), "Makefile skipped"
    both = policy.select(
        ["Makefile", f"{USER}/tasks/main.yml"], graph, makefile_affects_molecule=False
    )
    assert both.targets == (USER_TARGET,), "other paths still select"


def test_no_changed_paths_selects_nothing(graph: graph_module.Graph) -> None:
    """An empty change set reports why nothing runs."""
    result = policy.select([], graph)
    assert result.reason == "no scenarios selected: no changed paths", "clear reason"


def test_a_claimed_path_beats_the_ignore_list(
    tmp_path: Path,
) -> None:
    """A scenario that reads a file under an ignored name still claims it."""
    role(tmp_path, USER)
    write(tmp_path, f"{USER}/tasks/main.yml", "# reads ansible/group_vars/all.yml\n")
    write(tmp_path, "ansible/group_vars/all.yml")
    makefile(tmp_path, {"user-rocky10": (USER, "rocky10")})
    graph = graph_module.build_graph(tmp_path)
    result = policy.select(["ansible/group_vars/all.yml"], graph)
    assert result.targets == (USER_TARGET,), "the claim wins over the ignore pattern"


def test_deleting_a_role_directorys_last_file_does_not_select_nothing(
    tmp_path: Path,
) -> None:
    """A deleted directory leaves no prefix, yet its role is still under test."""
    role(tmp_path, USER)
    (tmp_path / USER / "tasks/main.yml").unlink()
    (tmp_path / USER / "tasks").rmdir()
    makefile(tmp_path, {"user-rocky10": (USER, "rocky10")})
    graph = graph_module.build_graph(tmp_path)
    result = policy.select([f"{USER}/tasks/main.yml"], graph)
    assert result.run_all, "an unclaimed path in a role under test runs the suite"
    assert "unclaimed" in result.reason, "the reason names the gap"


def test_a_sibling_scenario_of_a_role_under_test_is_still_ignored(
    tmp_path: Path,
) -> None:
    """Only the ``molecule`` directory of other scenarios stays unclaimed."""
    role(tmp_path, USER)
    write(tmp_path, f"{USER}/molecule/other/converge.yml")
    makefile(tmp_path, {"user-rocky10": (USER, "rocky10")})
    graph = graph_module.build_graph(tmp_path)
    result = policy.select([f"{USER}/molecule/other/converge.yml"], graph)
    assert (result.targets, result.run_all) == ((), False), "a sibling selects nothing"
