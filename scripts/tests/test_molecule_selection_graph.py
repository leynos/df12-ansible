"""The dependency graph is read from the repository, never written by hand.

Each test builds a throwaway repository and states one way a scenario comes to
depend on a file: a role it includes, a module it calls, a ``module_utils`` that
module imports, a filter it uses, a sibling scenario it names, a test its recipe
runs. The last tests hold the real repository to the same reading.
"""

from __future__ import annotations

from pathlib import Path

import molecule_selection_graph as graph_module
import pytest
from molecule_selection_repo import makefile, role, write

REPO = Path(__file__).resolve().parents[2]
USER = "ansible/ansible_collections/df12/workstation/roles/user"
SYSTEM = "ansible/ansible_collections/df12/workstation/roles/system"
SUPPORT = "ansible/ansible_collections/acme/tools/roles/support"
MODULES = "ansible/ansible_collections/acme/tools/plugins"


@pytest.fixture(name="repo")
def repo_fixture(tmp_path: Path) -> Path:
    """Return a repository with two plain roles and one collection role."""
    role(tmp_path, USER)
    role(tmp_path, SYSTEM)
    role(tmp_path, SUPPORT)
    makefile(
        tmp_path,
        {"user-rocky10": (USER, "rocky10"), "system-rocky10": (SYSTEM, "rocky10")},
    )
    return tmp_path


def _inputs(repo: Path, name: str) -> frozenset[str]:
    """Return the input prefixes of scenario *name* in *repo*."""
    return graph_module.build_graph(repo).inputs[f"molecule-scenario-{name}"]


def test_scenarios_come_from_the_makefile(repo: Path) -> None:
    """Targets, role directories and scenario names are parsed from recipes."""
    scenarios = graph_module.parse_scenarios((repo / "Makefile").read_text())
    assert [(s.target, s.role_dir, s.scenario) for s in scenarios] == [
        ("molecule-scenario-user-rocky10", USER, "rocky10"),
        ("molecule-scenario-system-rocky10", SYSTEM, "rocky10"),
    ], "the graph lists the Makefile's scenarios in order"


def test_a_role_owns_its_files_and_only_its_scenario(repo: Path) -> None:
    """A scenario owns its role's tasks and its own scenario directory."""
    write(repo, f"{USER}/molecule/other/converge.yml")
    inputs = _inputs(repo, "user-rocky10")
    assert f"{USER}/tasks" in inputs, "role tasks belong to the scenario"
    assert f"{USER}/molecule/rocky10" in inputs, "its own scenario directory too"
    assert f"{USER}/molecule/other" not in inputs, "a sibling scenario is not owned"
    assert not any(p.startswith(SYSTEM) for p in inputs), "another role is not owned"


def test_include_role_by_qualified_name_adds_that_role(repo: Path) -> None:
    """``include_role`` of a collection role adds its non-scenario files."""
    write(
        repo,
        f"{USER}/molecule/rocky10/prepare.yml",
        """
        - hosts: all
          tasks:
            - ansible.builtin.include_role:
                name: acme.tools.support
        """,
    )
    inputs = _inputs(repo, "user-rocky10")
    assert f"{SUPPORT}/tasks" in inputs, "the included role's tasks are inputs"
    assert f"{SUPPORT}/molecule/rocky10" not in inputs, "its scenarios are not"


def test_roles_list_and_meta_dependencies_are_followed(repo: Path) -> None:
    """``roles:`` and ``meta`` dependencies both count, transitively."""
    write(
        repo,
        f"{USER}/meta/main.yml",
        "dependencies:\n  - role: df12.workstation.system\n",
    )
    write(repo, f"{SYSTEM}/meta/main.yml", "dependencies:\n  - acme.tools.support\n")
    inputs = _inputs(repo, "user-rocky10")
    assert f"{SYSTEM}/tasks" in inputs, "a meta dependency is an input"
    assert f"{SUPPORT}/tasks" in inputs, "and so is its own dependency"


def test_a_templated_role_name_adds_nothing(repo: Path) -> None:
    """A role named by a template cannot be resolved, so it is not guessed."""
    write(
        repo,
        f"{USER}/molecule/rocky10/prepare.yml",
        """
        - hosts: all
          roles:
            - role: "{{ lookup('env', 'MOLECULE_PROJECT_DIRECTORY') }}"
        """,
    )
    assert not any(p.startswith(SYSTEM) for p in _inputs(repo, "user-rocky10")), (
        "the role under test is already owned; nothing else is added"
    )


def test_a_called_module_and_its_module_utils_are_inputs(repo: Path) -> None:
    """A module named in a task and the ``module_utils`` it imports are owned."""
    write(
        repo,
        f"{MODULES}/modules/widget.py",
        ("from ansible_collections.acme.tools.plugins.module_utils.helper import x\n"),
    )
    write(repo, f"{MODULES}/modules/unused.py")
    write(repo, f"{MODULES}/module_utils/helper.py", "x = 1\n")
    write(
        repo,
        f"{USER}/tasks/main.yml",
        "- name: use it\n  widget:\n    key: value\n",
    )
    inputs = _inputs(repo, "user-rocky10")
    assert f"{MODULES}/modules/widget.py" in inputs, "the called module"
    assert f"{MODULES}/module_utils/helper.py" in inputs, "its imported helper"
    assert f"{MODULES}/modules/unused.py" not in inputs, "an unrelated module"


def test_a_module_defined_twice_claims_every_definition(repo: Path) -> None:
    """A short module name that two collections define reaches both files."""
    write(repo, f"{MODULES}/modules/widget.py")
    write(repo, "ansible/ansible_collections/acme/more/plugins/modules/widget.py")
    write(repo, f"{USER}/tasks/main.yml", "- widget: {}\n")
    inputs = _inputs(repo, "user-rocky10")
    assert {
        f"{MODULES}/modules/widget.py",
        "ansible/ansible_collections/acme/more/plugins/modules/widget.py",
    } <= inputs, "both definitions are inputs"


def test_a_filter_used_in_an_expression_is_an_input(repo: Path) -> None:
    """A filter plugin is claimed by its name appearing after a pipe."""
    write(repo, f"{MODULES}/filter/creds.py", "FILTERS = {'creds_of': 1}\n")
    write(
        repo,
        f"{USER}/tasks/main.yml",
        '- ansible.builtin.debug:\n    msg: "{{ x | creds_of }}"\n',
    )
    assert f"{MODULES}/filter/creds.py" in _inputs(repo, "user-rocky10"), (
        "the filter file is an input"
    )


def test_a_named_repository_path_is_an_input_but_a_container_is_not(
    repo: Path,
) -> None:
    """A path inside a role claims it; the ``ansible/roles`` container claims none."""
    write(repo, f"{USER}/tasks/main.yml", f"# see {SYSTEM}/tasks and ansible/roles\n")
    inputs = _inputs(repo, "user-rocky10")
    assert f"{SYSTEM}/tasks" in inputs, "a path inside another role claims that role"
    assert "ansible/roles" not in inputs, "a bare container claims nothing"


def test_markdown_mentions_do_not_create_dependencies(repo: Path) -> None:
    """Documentation inside a role names paths without depending on them."""
    write(repo, f"{USER}/README.md", f"See {SYSTEM}/tasks for details.\n")
    assert f"{SYSTEM}/tasks" not in _inputs(repo, "user-rocky10"), (
        "a README mention is not a dependency"
    )


def test_a_scenario_that_names_a_sibling_owns_it(repo: Path) -> None:
    """Naming ``other/`` inside a scenario file adds that sibling scenario."""
    write(repo, f"{USER}/molecule/other/converge.yml")
    write(repo, f"{USER}/molecule/rocky10/prepare.yml", "src: ../other/files\n")
    assert f"{USER}/molecule/other" in _inputs(repo, "user-rocky10"), (
        "the named sibling scenario is an input"
    )


def test_a_recipe_test_brings_its_helpers_and_pytest_context(tmp_path: Path) -> None:
    """A test run by the recipe, its local imports and pytest config are owned."""
    role(tmp_path, USER)
    write(tmp_path, "tests/test_user.py", "import helper\n")
    write(tmp_path, "tests/helper.py")
    write(tmp_path, "tests/conftest.py")
    write(tmp_path, "pyproject.toml")
    makefile(
        tmp_path,
        {"user-rocky10": (USER, "rocky10")},
        extra="molecule-scenario-user-rocky10-extra:\n\tpytest tests/test_user.py\n",
    )
    scenarios = graph_module.parse_scenarios((tmp_path / "Makefile").read_text())
    assert scenarios[0].tests == (), "tests belong to the recipe that runs them"
    (tmp_path / "Makefile").write_text(
        (tmp_path / "Makefile")
        .read_text()
        .replace("-s rocky10", "-s rocky10 && pytest tests/test_user.py")
    )
    inputs = _inputs(tmp_path, "user-rocky10")
    assert {"tests/test_user.py", "tests/helper.py", "tests/conftest.py"} <= inputs, (
        "the test and its helpers are inputs"
    )
    assert "pyproject.toml" in inputs, "pytest's rootdir config is an input"


def test_role_dependants_inverts_the_graph(repo: Path) -> None:
    """The role table lists, for each role, the scenarios that reach it."""
    write(
        repo,
        f"{USER}/meta/main.yml",
        "dependencies:\n  - role: df12.workstation.system\n",
    )
    table = graph_module.role_dependants(graph_module.build_graph(repo))
    assert table[SYSTEM] == (
        "molecule-scenario-system-rocky10",
        "molecule-scenario-user-rocky10",
    ), "a dependency is reached by its dependants and itself"


def test_an_unreadable_makefile_is_an_error(tmp_path: Path) -> None:
    """No scenario list is a failure, never an empty graph."""
    write(tmp_path, "Makefile", "all:\n\t@true\n")
    with pytest.raises(graph_module.GraphError, match="declares no"):
        graph_module.build_graph(tmp_path)


def test_a_site_hook_entry_in_the_scenario_list_is_skipped(repo: Path) -> None:
    """The public Makefile's `$(SITE_...)` hook names no scenario of its own.

    The private layer fills the hook with scenarios that the public Makefile
    does not define, so reading it as a target would fail every selection.
    """
    text = (repo / "Makefile").read_text()
    first = "\tmolecule-scenario-user-rocky10 \\\n"
    assert first in text, "the fixture lists the user scenario first"
    write(
        repo,
        "Makefile",
        text.replace(first, first + "\t$(SITE_MOLECULE_SCENARIO_TARGETS) \\\n"),
    )
    scenarios = graph_module.parse_scenarios((repo / "Makefile").read_text())
    assert [s.target for s in scenarios] == [
        "molecule-scenario-user-rocky10",
        "molecule-scenario-system-rocky10",
    ], "only the scenarios the file defines may be listed"


def test_a_recipe_without_a_role_is_an_error(tmp_path: Path) -> None:
    """A target whose recipe names no role and scenario cannot be placed."""
    write(
        tmp_path,
        "Makefile",
        "MOLECULE_SCENARIO_TARGETS = \\\n\tmolecule-scenario-x\n\n"
        "molecule-scenario-x:\n\t@true\n",
    )
    with pytest.raises(graph_module.GraphError, match="cannot read the role"):
        graph_module.build_graph(tmp_path)


def test_every_real_scenario_target_is_in_the_graph() -> None:
    """Contract: no ``molecule-scenario-*`` target escapes the graph.

    A target the Makefile defines but does not list, or lists but the graph
    cannot place, would be skipped by every selection. The scenario directory
    and the role under test must also exist.
    """
    text = (REPO / "Makefile").read_text()
    defined = {
        name for name in _defined_targets(text) if name.startswith("molecule-scenario-")
    }
    graph = graph_module.build_graph(REPO)
    covered = {s.target for s in graph.scenarios}
    assert defined == covered, f"uncovered targets: {sorted(defined ^ covered)}"
    for scenario in graph.scenarios:
        directory = REPO / scenario.role_dir / "molecule" / scenario.scenario
        assert directory.is_dir(), f"{scenario.target}: {directory} is missing"
        assert graph.inputs[scenario.target], f"{scenario.target} owns nothing"


def _defined_targets(makefile_text: str) -> set[str]:
    """Return the target names the Makefile defines with a recipe."""
    import re

    return set(re.findall(r"^(molecule-scenario-[\w-]+):", makefile_text, re.MULTILINE))
