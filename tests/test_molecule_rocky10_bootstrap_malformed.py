"""Files that the repository bootstrap contract must refuse, and never change.

Ansible rejects these files for their structure. Had the readers taken one for
an empty file, a DNF task or a bootstrap in it would have gone unseen and the
contract would have passed.
"""

import collections.abc as cabc
from pathlib import Path

import pytest
from molecule_playbook_tasks import play_tasks_with_guards, role_tasks
from molecule_rocky10_bootstrap_contract import (
    bootstrap_contract_violations,
    discover_dnf_using_scenarios,
)
from molecule_scenario_builder import BOOTSTRAP, INSTALL, play_of, write_role_file
from molecule_unconditional_tasks import unconditional_tasks

_PREPARE = "molecule/rocky10/prepare.yml"
_PLAY = "- name: Prepare\n  hosts: all\n"
_PLAYBOOKS = {
    "scalar-document": "just-a-scalar\n",
    "mapping-document": "tasks: []\n",
    "bare-play": "- a bare play\n",
    "scalar-tasks": f"{_PLAY}  tasks: not-a-list\n",
    "mapping-tasks": f"{_PLAY}  tasks: {{name: Install}}\n",
    "bare-task": f"{play_of(INSTALL)}    - a bare task\n",
    "scalar-handlers": f"{play_of(INSTALL)}  handlers: not-a-list\n",
    "scalar-handlers-alone": f"{_PLAY}  handlers: not-a-list\n",
    "bare-handler-alone": f"{_PLAY}  handlers: [a bare task]\n",
    "scalar-handler-block": f"{_PLAY}  handlers: [{{block: not-a-list}}]\n",
    "scalar-roles": f"{play_of(INSTALL)}  roles: sample\n",
    "scalar-block": play_of("- name: Group\n  block: not-a-list\n"),
}


def _judge(path: Path) -> list[str]:
    """Hold the scenario of the playbook at *path* to the contract.

    Returns
    -------
    list[str]
        The contract's diagnostics.
    """
    return bootstrap_contract_violations(path.parent)


@pytest.mark.parametrize("body", _PLAYBOOKS.values(), ids=_PLAYBOOKS)
@pytest.mark.parametrize("read", [play_tasks_with_guards, _judge])
def test_a_malformed_playbook_is_an_error(
    tmp_path: Path, read: cabc.Callable[[Path], object], body: str
) -> None:
    """Both the reader and the contract say so, and name the file."""
    path = write_role_file(tmp_path, _PREPARE, body)

    with pytest.raises(TypeError, match=r"prepare\.yml: expected a"):
        read(path)


@pytest.mark.parametrize("body", ["not-a-list\n", "- a bare task\n"])
@pytest.mark.parametrize("directory", ["tasks", "handlers"])
def test_a_malformed_role_file_is_an_error(
    tmp_path: Path, directory: str, body: str
) -> None:
    """Discovery cannot tell whether such a role runs DNF, so it stops."""
    write_role_file(tmp_path, _PREPARE, play_of(BOOTSTRAP))
    path = write_role_file(tmp_path, f"{directory}/main.yml", body)

    with pytest.raises(TypeError, match=r"main\.yml: expected a"):
        role_tasks(path.parents[1])


def test_discovery_stops_at_a_malformed_playbook(tmp_path: Path) -> None:
    """One of the scenario's own names is a playbook, whatever it holds."""
    write_role_file(tmp_path, _PREPARE, play_of(BOOTSTRAP))
    write_role_file(tmp_path, "molecule/rocky10/converge.yml", "tasks: []\n")

    with pytest.raises(TypeError, match=r"converge\.yml: expected a"):
        discover_dnf_using_scenarios(tmp_path)


@pytest.mark.parametrize("name", ["tasks/main.yml", "molecule/rocky10/verify.yml"])
def test_discovery_reads_on_after_it_has_found_dnf(tmp_path: Path, name: str) -> None:
    """A scenario already known to need the bootstrap hides no malformed file."""
    write_role_file(tmp_path, _PREPARE, play_of(BOOTSTRAP, INSTALL))
    write_role_file(tmp_path, "molecule/rocky10/converge.yml", play_of(INSTALL))
    write_role_file(tmp_path, name, "not-a-list\n")

    with pytest.raises(TypeError, match=rf"{Path(name).name}: expected a"):
        discover_dnf_using_scenarios(tmp_path)


@pytest.mark.parametrize("section", ["tasks", "handlers", "roles", "pre_tasks"])
def test_an_empty_section_holds_no_tasks(tmp_path: Path, section: str) -> None:
    """Ansible accepts a key without a value."""
    path = write_role_file(tmp_path, _PREPARE, f"{_PLAY}  {section}:\n")

    assert not play_tasks_with_guards(path), "an empty section was read as tasks"


def test_a_settings_file_is_not_a_playbook(tmp_path: Path) -> None:
    """``collections.yml`` stands beside the playbooks and is a mapping."""
    path = write_role_file(tmp_path, _PREPARE, play_of(BOOTSTRAP, INSTALL))
    write_role_file(tmp_path, "molecule/rocky10/collections.yml", "collections: []\n")

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the scenario was not found"
    )


def _tree(root: Path) -> dict[Path, tuple[int, bytes]]:
    """Return every file below *root* with its modification time and content.

    Returns
    -------
    dict[pathlib.Path, tuple[int, bytes]]
        Equal for two readings only if no file was written, added or removed.
    """
    return {
        path: (path.stat().st_mtime_ns, path.read_bytes())
        for path in root.rglob("*")
        if path.is_file()
    }


def test_discovery_validation_and_the_readers_write_nothing(tmp_path: Path) -> None:
    """They read a scenario that breaks the contract and leave it as it was."""
    path = write_role_file(tmp_path, _PREPARE, play_of(INSTALL, BOOTSTRAP))
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    before = _tree(tmp_path)

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "it must be examined"
    )
    assert bootstrap_contract_violations(path.parent), "it must be refused"
    assert play_tasks_with_guards(path), "the playbook must be read"
    assert unconditional_tasks(path), "the playbook must be read"
    assert role_tasks(path.parents[2]), "the role must be read"

    assert _tree(tmp_path) == before, "a reader changed the scenario"
