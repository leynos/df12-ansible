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
        "packages/molecule/rocky10-gh-clean",
        "packages/molecule/rocky10-gh-epel-current",
        "packages/molecule/rocky10-gh-migration",
        "packages/molecule/rocky10-gh-local-origin",
        "packages/molecule/rocky10-gh-opt-out",
        "packages/molecule/rocky10-gh-partial-keyring",
    ],
)
def test_installer_scenarios_check_fresh_and_converged_state(scenario: str) -> None:
    """Fresh and converged dry runs must remain part of the full Molecule gate.

    A scenario may add further dry runs after verify; only the first two are
    ordered around convergence here.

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
    assert len(checks) >= 2, "each installer needs fresh and converged check actions"
    assert (
        sequence.index("prepare")
        < checks[0]
        < sequence.index("converge")
        < sequence.index("idempotence")
        < checks[1]
        < sequence.index("verify")
    ), "the dry runs must bracket real convergence and precede final verification"


def test_gh_migration_dry_runs_a_staged_host_after_verify() -> None:
    """The gh migration scenario dry-runs a host staged to predict an install.

    The stage puts gh back at the older build with the key and repository in
    place, so the role's post-install assertions meet a dry run that predicts a
    change; ``check`` after ``side_effect`` is the only step that exercises it.
    """
    document = load_yaml_mapping(
        ROLE_ROOT / "packages/molecule/rocky10-gh-migration/molecule.yml"
    )
    settings = document.get("scenario")
    assert isinstance(settings, dict), "the scenario must define its test sequence"
    sequence = settings.get("test_sequence")
    assert isinstance(sequence, list), "the test sequence must be a list"
    stage = sequence.index("side_effect")
    assert sequence.index("verify") < stage < len(sequence) - 1, (
        "the staging step must follow verify and precede a later action"
    )
    assert sequence[stage + 1] == "check", (
        "the staged host must be dry-run immediately after it is staged"
    )


def test_gh_clean_proves_the_unavailable_upstream_failure_after_verify() -> None:
    """The clean gh scenario drives the rescue path with an unsatisfiable minimum."""
    scenario = ROLE_ROOT / "packages/molecule/rocky10-gh-clean"
    document = load_yaml_mapping(scenario / "molecule.yml")
    settings = document.get("scenario")
    assert isinstance(settings, dict), "the scenario must define its test sequence"
    sequence = settings.get("test_sequence")
    assert isinstance(sequence, list), "the test sequence must be a list"
    final_destroy = len(sequence) - 1 - sequence[::-1].index("destroy")
    assert sequence.index("verify") < sequence.index("side_effect") < final_destroy, (
        "the failure step must run on the converged host, before teardown"
    )
    text = (scenario / "side_effect.yml").read_text(encoding="utf-8")
    for needle in (
        'packages_gh_minimum_version: "99.0.0"',
        "EPEL is deliberately not used as a fallback",
        "rescue:",
        "packages_gh_after.stdout == packages_gh_before.stdout",
    ):
        assert needle in text, f"side_effect.yml must contain {needle!r}"


def test_gh_partial_keyring_converges_again_after_a_key_is_removed() -> None:
    """The keyring scenario removes the second key, then converges and settles.

    The second converge runs against an installed gh, so no dnf transaction
    can import the key; only the role's own import can repair the keyring.
    """
    document = load_yaml_mapping(
        ROLE_ROOT / "packages/molecule/rocky10-gh-partial-keyring/molecule.yml"
    )
    settings = document.get("scenario")
    assert isinstance(settings, dict), "the scenario must define its test sequence"
    sequence = settings.get("test_sequence")
    assert isinstance(sequence, list), "the test sequence must be a list"
    stage = sequence.index("side_effect")
    assert sequence[stage + 1 : stage + 4] == ["converge", "idempotence", "verify"], (
        "the repair must be converged, proven idempotent and verified"
    )
    assert sequence.index("verify") < stage, "the first verify precedes the removal"
