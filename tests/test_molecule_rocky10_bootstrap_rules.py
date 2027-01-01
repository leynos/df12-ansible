"""Each rule of the Rocky 10 repository bootstrap contract, on its own.

A scenario here breaks one rule and keeps the others, so the contract must give
that rule's diagnostic and no other. The cases that vary how a rule is broken
are in :mod:`test_molecule_rocky10_bootstrap_coverage` and its neighbours.
"""

from pathlib import Path

import pytest
from molecule_rocky10_bootstrap_contract import (
    bootstrap_contract_violations,
    expected_collections_root,
)
from molecule_scenario_builder import BOOTSTRAP, INSTALL, play_of, write_role_file

_SOUND = {"prepare.yml": play_of(BOOTSTRAP, INSTALL)}
_BROKEN = {
    "dnf-before-prepare": (
        _SOUND | {"create.yml": play_of(INSTALL)},
        "create.yml runs before prepare",
    ),
    "another-playbook": (
        _SOUND
        | {
            "molecule.yml": "provisioner: {playbooks: {prepare: other.yml}}\n",
            "other.yml": play_of(BOOTSTRAP),
        },
        "must prepare with prepare.yml, not other.yml",
    ),
    "no-playbook": ({"molecule.yml": "driver: {}\n"}, "must have a prepare.yml"),
    "no-include": ({"prepare.yml": play_of(INSTALL)}, "exactly once, found 0"),
    "two-includes": (
        {"prepare.yml": play_of(BOOTSTRAP, BOOTSTRAP)},
        "exactly once, found 2",
    ),
    "name": (
        {"prepare.yml": play_of(BOOTSTRAP.replace("Bootstrap Rocky", "Mend"))},
        "must be named 'Bootstrap Rocky repos', got 'Mend repos'",
    ),
    "uncertain": (
        {"prepare.yml": play_of(f"{BOOTSTRAP}  when: wanted\n", INSTALL)},
        "must be an unconditional task",
    ),
    "late": (
        {"prepare.yml": play_of(INSTALL, BOOTSTRAP)},
        "(bootstrap at 1, guarding task at 0)",
    ),
}


def _scenario(root: Path, files: dict[str, str]) -> Path:
    """Write a scenario of *files* and return its directory.

    Returns
    -------
    pathlib.Path
        ``molecule/rocky10`` in the sample role.
    """
    for name, body in files.items():
        write_role_file(root, f"molecule/rocky10/{name}", body)
    return root / "ansible/roles/sample/molecule/rocky10"


def test_a_sound_scenario_breaks_no_rule(tmp_path: Path) -> None:
    """The scenario that the other cases alter passes as it stands."""
    assert not bootstrap_contract_violations(_scenario(tmp_path, _SOUND)), (
        "the control must pass"
    )


@pytest.mark.parametrize(("files", "expected"), _BROKEN.values(), ids=_BROKEN)
def test_each_rule_is_reported_alone(
    tmp_path: Path, files: dict[str, str], expected: str
) -> None:
    """One broken rule gives its own diagnostic, and only that."""
    violations = bootstrap_contract_violations(_scenario(tmp_path, files))

    assert len(violations) == 1, violations
    assert expected in violations[0], violations


def test_two_broken_rules_are_both_reported(tmp_path: Path) -> None:
    """One rule does not hide another."""
    files = {
        "create.yml": play_of(INSTALL),
        "prepare.yml": play_of(INSTALL, f"{BOOTSTRAP}  when: wanted\n"),
    }

    violations = bootstrap_contract_violations(_scenario(tmp_path, files))

    assert [
        next(
            word
            for word in ("before prepare", "unconditional", "guarding")
            if word in v
        )
        for v in violations
    ] == ["before prepare", "unconditional", "guarding"], violations


def test_the_collections_root_is_relative_to_the_given_repository(
    tmp_path: Path,
) -> None:
    """The path leads from the role to the collections of that repository."""
    found = expected_collections_root(tmp_path, _scenario(tmp_path, _SOUND))

    assert found == "${MOLECULE_PROJECT_DIRECTORY}/../../ansible_collections", found
