"""The order of a scenario's playbooks, as the bootstrap contract reads it.

Molecule runs some playbooks before ``prepare.yml``, and ``molecule.yml`` can
change the order and the files. These cases use scenarios written to a temporary
directory. The order of tasks within a playbook is covered by
:mod:`test_molecule_rocky10_bootstrap_validator`.
"""

from pathlib import Path

import pytest
from molecule_rocky10_bootstrap_contract import (
    bootstrap_contract_violations,
    discover_dnf_using_scenarios,
)
from molecule_scenario_builder import (
    BOOTSTRAP,
    INSTALL,
    PROBE,
    play_of,
    write_role_file,
)

_SCENARIO = "molecule/rocky10"


def _prepared(root: Path, config: str = "driver: {}\n") -> Path:
    """Write a scenario that bootstraps in ``prepare.yml``; return that file."""
    write_role_file(root, f"{_SCENARIO}/molecule.yml", config)
    return write_role_file(root, f"{_SCENARIO}/prepare.yml", play_of(BOOTSTRAP))


@pytest.mark.parametrize("playbook", ["create.yml", "destroy.yml"])
def test_dnf_before_prepare_is_refused(tmp_path: Path, playbook: str) -> None:
    """Molecule's own sequence runs these two before ``prepare.yml``."""
    path = _prepared(tmp_path)
    write_role_file(tmp_path, f"{_SCENARIO}/{playbook}", play_of(INSTALL))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the playbook must be read"
    )
    violations = bootstrap_contract_violations(path.parent)
    assert any(playbook in text for text in violations), violations


@pytest.mark.parametrize("playbook", ["create.yml", "converge.yml", "verify.yml"])
def test_other_playbooks_need_nothing_more(tmp_path: Path, playbook: str) -> None:
    """One without DNF may come first, and one with DNF may come later."""
    path = _prepared(tmp_path)
    body = PROBE if playbook == "create.yml" else INSTALL
    write_role_file(tmp_path, f"{_SCENARIO}/{playbook}", play_of(body))

    assert not bootstrap_contract_violations(path.parent), (
        "prepare runs the bootstrap first"
    )


@pytest.mark.parametrize(
    ("sequence", "is_refused"),
    [
        ("[create, converge, prepare]", True),
        ("[create, converge]", True),
        ("[create, prepare, converge, destroy]", False),
    ],
)
def test_the_configured_sequence_decides(
    tmp_path: Path, sequence: str, *, is_refused: bool
) -> None:
    """A scenario may run ``converge`` first, or never run ``prepare``."""
    config = f"scenario:\n  test_sequence: {sequence}\n"
    path = _prepared(tmp_path, config)
    write_role_file(tmp_path, f"{_SCENARIO}/converge.yml", play_of(INSTALL))

    violations = bootstrap_contract_violations(path.parent)

    assert bool(violations) is is_refused, violations


def test_a_playbook_configured_elsewhere_is_read(tmp_path: Path) -> None:
    """``provisioner.playbooks`` may name a file outside the scenario."""
    config = "provisioner:\n  playbooks:\n    create: ../shared/start.yml\n"
    path = _prepared(tmp_path, config)
    write_role_file(tmp_path, "molecule/shared/start.yml", play_of(INSTALL))

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "the file must be read"
    )
    violations = bootstrap_contract_violations(path.parent)
    assert any("start.yml" in text for text in violations), violations


@pytest.mark.parametrize(
    ("name", "is_refused"), [("prepare.yml", False), ("other.yml", True)]
)
def test_the_scenario_must_prepare_with_its_own_playbook(
    tmp_path: Path, name: str, *, is_refused: bool
) -> None:
    """A right ``prepare.yml`` proves nothing when Molecule runs another file."""
    path = _prepared(tmp_path, f"provisioner:\n  playbooks:\n    prepare: {name}\n")
    write_role_file(tmp_path, f"{_SCENARIO}/other.yml", play_of(INSTALL))

    violations = bootstrap_contract_violations(path.parent)

    assert any("other.yml" in text for text in violations) is is_refused, violations


def test_a_bootstrap_play_for_some_hosts_is_refused(tmp_path: Path) -> None:
    """A later play could run DNF on a host that the bootstrap left out."""
    path = _prepared(tmp_path)
    some = play_of(BOOTSTRAP).replace("hosts: all", "hosts: first")
    path.write_text(f"{some}{play_of(INSTALL)}", encoding="utf-8")

    violations = bootstrap_contract_violations(path.parent)

    assert any("every host" in text for text in violations), violations


def test_a_bootstrap_for_one_host_is_refused(tmp_path: Path) -> None:
    """``run_once`` would leave every other host without the bootstrap."""
    write_role_file(tmp_path, "tasks/main.yml", INSTALL)
    once = play_of(f"{BOOTSTRAP}  run_once: true\n")
    path = write_role_file(tmp_path, f"{_SCENARIO}/prepare.yml", once)

    violations = bootstrap_contract_violations(path.parent)

    assert any("unconditional" in text for text in violations), violations


def test_a_scenario_that_bootstraps_without_visible_dnf_is_held(
    tmp_path: Path,
) -> None:
    """Including the bootstrap declares DNF that the contract cannot see."""
    path = _prepared(tmp_path)

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "it must be held to it"
    )
    assert not bootstrap_contract_violations(path.parent), (
        "the bootstrap itself is right"
    )

    path.write_text(play_of(f"{BOOTSTRAP}  when: wanted\n"), encoding="utf-8")

    assert discover_dnf_using_scenarios(tmp_path) == [path.parent], (
        "it must be held to it"
    )
    assert bootstrap_contract_violations(path.parent), "it must still be unconditional"
