"""Keep dry runs on both sides of each installer scenario's convergence."""

from pathlib import Path

import pytest
from test_yaml_task_utils import load_yaml_mapping

ROLE_ROOT = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles"
)


@pytest.mark.parametrize(
    "scenario",
    [
        "shellcheck/molecule/rocky10",
        "shellcheck/molecule/rocky10-link",
        "dafny/molecule/rocky10",
        "dafny/molecule/rocky10-update",
        "infra_tools/molecule/rocky10",
        "infra_tools/molecule/rocky10-update",
    ],
)
def test_installer_scenarios_check_fresh_and_converged_state(scenario: str) -> None:
    """Fresh and converged dry runs must remain part of the full Molecule gate.

    Parameters
    ----------
    scenario : str
        Installer scenario path relative to the workstation collection's roles directory.
    """
    document = load_yaml_mapping(ROLE_ROOT / scenario / "molecule.yml")
    settings = document.get("scenario")
    assert isinstance(settings, dict), "the installer must define its test sequence"
    sequence = settings.get("test_sequence")
    assert isinstance(sequence, list), "the installer test sequence must be a list"
    checks = [index for index, action in enumerate(sequence) if action == "check"]
    assert len(checks) == 2, "each installer needs fresh and converged check actions"
    assert (
        sequence.index("prepare")
        < checks[0]
        < sequence.index("converge")
        < sequence.index("idempotence")
        < checks[1]
        < sequence.index("verify")
    ), "the dry runs must bracket real convergence and precede final verification"
