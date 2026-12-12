"""Dependency and workflow contracts for Podman Molecule scenarios."""

from pathlib import Path

import yaml
from test_molecule_parallel import (
    CONTAINERS_PODMAN_COLLECTION,
    CONTAINERS_PODMAN_VERSION,
    MOLECULE_PODMAN_DRIVER_DEFAULT,
    MOLECULE_WORKFLOW,
    REPO_ROOT,
    _assert_playbook_scopes_fact_gathering,
    _dependency_manifest_candidates,
    _manifest_declares_collection,
)


def test_podman_molecule_scenarios_install_podman_collection() -> None:
    """Podman scenarios must provision the collection the driver requires."""
    molecule_files = sorted(Path(REPO_ROOT / "ansible").rglob("molecule.yml"))
    podman_molecule_files: list[Path] = []

    for molecule_file in molecule_files:
        config = yaml.safe_load(molecule_file.read_text(encoding="utf-8"))
        if config.get("driver", {}).get("name") != MOLECULE_PODMAN_DRIVER_DEFAULT:
            continue

        podman_molecule_files.append(molecule_file)
        dependency = config.get("dependency", {})
        assert not (
            isinstance(dependency, dict) and dependency.get("enabled") is False
        ), f"{molecule_file} disables Galaxy dependency installation"

        if "ansible_collections" in molecule_file.parts:
            options = (
                dependency.get("options", {}) if isinstance(dependency, dict) else {}
            )
            assert config.get("prerun") is False, (
                f"{molecule_file} must not let Molecule prerun rewrite the source collection"
            )
            assert isinstance(options, dict), "Assertion condition failed"
            assert options.get("collections-path") == "~/.ansible/collections", (
                f"{molecule_file} must not install Galaxy dependencies into the source collection"
            )
            # Molecule passes every dependency option to the role install as
            # well, and `ansible-galaxy install` rejects `--collections-path`,
            # so a scenario-level role file fails the dependency stage.
            assert not (molecule_file.parent / "requirements.yml").exists(), (
                f"{molecule_file} must declare collections in collections.yml, "
                "not in a requirements.yml role file"
            )

        manifests = _dependency_manifest_candidates(molecule_file, config)
        assert any(
            _manifest_declares_collection(
                manifest, CONTAINERS_PODMAN_COLLECTION, CONTAINERS_PODMAN_VERSION
            )
            for manifest in manifests
        ), (
            f"{molecule_file} does not install {CONTAINERS_PODMAN_COLLECTION}=={CONTAINERS_PODMAN_VERSION}"
        )

    assert podman_molecule_files, "Assertion condition failed"


class TestMoleculeWorkflow:
    """Exercise the molecule workflow contract."""

    def test_molecule_workflow_uses_least_privilege(self) -> None:
        """The CI job should be read-only by default."""
        workflow = yaml.safe_load(MOLECULE_WORKFLOW.read_text(encoding="utf-8"))

        assert workflow["permissions"] == {"contents": "read"}, (
            "Assertion condition failed"
        )

    def test_molecule_fact_gathering_is_scoped_when_enabled(self) -> None:
        """Molecule playbooks should make fact-gathering scope explicit."""
        playbooks = sorted(Path(REPO_ROOT / "ansible").rglob("molecule/rocky10/*.yml"))
        assert playbooks, "expected at least one Rocky 10 Molecule playbook"
        for playbook in playbooks:
            _assert_playbook_scopes_fact_gathering(playbook)
