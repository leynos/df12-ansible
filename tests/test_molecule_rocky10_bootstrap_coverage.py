"""Which Rocky 10 scenarios the repository bootstrap contract reaches.

Each case is a scenario that DNF reaches by a route other than a task in
``molecule/rocky10/prepare.yml``: a differently named scenario, an imported
playbook, or the role under test. The ordering rules are covered by
:mod:`test_molecule_rocky10_bootstrap_validator`.
"""

from pathlib import Path

import pytest
from molecule_playbook_tasks import play_tasks, role_tasks
from molecule_rocky10_bootstrap_contract import (
    BOOTSTRAP_ROLE,
    BOOTSTRAP_TASK_NAME,
    BOOTSTRAP_TASKS_FROM,
    bootstrap_contract_violations,
    discover_dnf_using_fixtures,
)

_BOOTSTRAP = f"""\
- name: {BOOTSTRAP_TASK_NAME}
  ansible.builtin.include_role:
    name: {BOOTSTRAP_ROLE}
    tasks_from: {BOOTSTRAP_TASKS_FROM}
"""
_INSTALL = "- name: Install\n  ansible.builtin.dnf: {name: acl}\n"
_PROBE = "- name: Probe\n  ansible.builtin.command: /bin/true\n"


def _play(*tasks: str) -> str:
    """Return one play that runs ``tasks``."""
    body = "".join(f"    {line}\n" for task in tasks for line in task.splitlines())
    return f"- name: Prepare\n  hosts: all\n  tasks:\n{body}"


def _import(path: str, key: str = "ansible.builtin.import_playbook") -> str:
    """Return a playbook import, written with the module name ``key``."""
    return f"- name: Import\n  {key}: {path}\n"


def _write(root: Path, relative: str, body: str) -> Path:
    """Write one file of a role named ``sample`` and return its path."""
    path = root / "ansible/roles/sample" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\n{body}", encoding="utf-8")
    return path


def test_a_scenario_with_a_suffix_is_examined(tmp_path: Path) -> None:
    """A ``rocky10-*`` scenario cannot run DNF without the bootstrap."""
    path = _write(tmp_path, "molecule/rocky10-daemon/prepare.yml", _play(_INSTALL))

    assert discover_dnf_using_fixtures(tmp_path) == [path], "it must be discovered"
    assert bootstrap_contract_violations(path), "the missing bootstrap must be reported"


@pytest.mark.parametrize("key", ["ansible.builtin.import_playbook", "import_playbook"])
def test_an_imported_install_needs_the_bootstrap(tmp_path: Path, key: str) -> None:
    """DNF behind an import is found, and the missing bootstrap reported."""
    _write(tmp_path, "molecule/shared/prepare.yml", _play(_INSTALL))
    path = _write(
        tmp_path, "molecule/rocky10/prepare.yml", _import("../shared/prepare.yml", key)
    )

    assert discover_dnf_using_fixtures(tmp_path) == [path], "the import must be read"
    assert bootstrap_contract_violations(path), "the missing bootstrap must be reported"


@pytest.mark.parametrize("bootstrap_first", [True, False])
def test_an_imported_bootstrap_counts_where_it_is_imported(
    tmp_path: Path, *, bootstrap_first: bool
) -> None:
    """An imported bootstrap guards what follows the import, and nothing before."""
    _write(tmp_path, "molecule/shared/prepare.yml", _play(_BOOTSTRAP))
    parts = [_import("../shared/prepare.yml"), _play(_INSTALL)]
    path = _write(
        tmp_path,
        "molecule/rocky10/prepare.yml",
        "".join(parts if bootstrap_first else reversed(parts)),
    )

    violations = bootstrap_contract_violations(path)

    assert bool(violations) is not bootstrap_first, violations


@pytest.mark.parametrize(
    "module", ["ansible.builtin.dnf", "ansible.builtin.package", "dnf", "package"]
)
def test_a_role_that_runs_dnf_needs_the_bootstrap(tmp_path: Path, module: str) -> None:
    """DNF only in the role, in any task file and nested, selects its scenario."""
    _write(
        tmp_path,
        "tasks/nested/install.yml",
        "- name: Install\n  block:\n"
        f"    - name: Inner\n      {module}: {{name: acl}}\n",
    )
    path = _write(tmp_path, "molecule/rocky10/prepare.yml", _play(_PROBE))

    assert discover_dnf_using_fixtures(tmp_path) == [path], "the role must be read"
    assert bootstrap_contract_violations(path), "the missing bootstrap must be reported"

    path.write_text(_play(_PROBE, _BOOTSTRAP), encoding="utf-8")

    assert not bootstrap_contract_violations(path), (
        "the bootstrap anywhere in prepare runs before the role"
    )


def test_a_scenario_without_dnf_is_left_alone(tmp_path: Path) -> None:
    """Neither the playbook, its import nor the role runs DNF."""
    _write(tmp_path, "tasks/main.yml", _PROBE)
    _write(tmp_path, "molecule/shared/prepare.yml", _play(_PROBE))
    _write(tmp_path, "molecule/rocky10/prepare.yml", _import("../shared/prepare.yml"))

    assert not discover_dnf_using_fixtures(tmp_path), "no scenario here runs DNF"


def test_plays_keep_their_order_around_an_import(tmp_path: Path) -> None:
    """An import's tasks take the place of the import."""
    _write(tmp_path, "molecule/shared/prepare.yml", _play(_INSTALL))
    path = _write(
        tmp_path,
        "molecule/rocky10/prepare.yml",
        _play(_PROBE) + _import("../shared/prepare.yml") + _play(_BOOTSTRAP),
    )

    assert [task["name"] for task in play_tasks(path)] == [
        "Probe",
        "Install",
        BOOTSTRAP_TASK_NAME,
    ], "tasks must be listed in the order Ansible runs them"


def test_a_role_without_tasks_has_none(tmp_path: Path) -> None:
    """A role directory with no ``tasks`` yields an empty list."""
    assert not role_tasks(tmp_path), "a missing directory holds no tasks"
