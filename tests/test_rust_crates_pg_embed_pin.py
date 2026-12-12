"""pg-embed-setup-unpriv is installed at one named version, from a verified archive.

The rest of the ``rust_crates`` binstall loop follows each tool's latest
release. pg-embed-setup-unpriv does not: the repositories whose database
tests run on it pin a version, and a workstation that drifted ahead of them
would provision a different PostgreSQL bootstrap from the one their CI runs.
So the version is named here, not merely required to be present.

cargo-binstall reads no checksum for this crate, so the role installs it from
the release archive after ``get_url`` has matched the archive against its
``.sha256`` sidecar. These cases hold that wiring; the behaviour, including
the refusal of a mismatched archive, is driven through Ansible in
``test_rust_crates_pg_embed_verified.py``.
"""

import typing as typ
from pathlib import Path

import yaml
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/rust_crates"
CRATE = "pg-embed-setup-unpriv"
# The release the estate's consumers pin. Changing it is a decision made with
# them, so the value is asserted rather than any well-formed version.
PINNED_VERSION = "0.5.2"
FIXTURE_BASE = "file:///tmp/pg-embed-release"
SCENARIOS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/rust_crates/molecule/rocky10/converge.yml",
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/mcp_cli/molecule/rocky10/converge.yml",
)


def _defaults() -> dict[str, object]:
    """Return the role's defaults."""
    return yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))


def test_the_crate_is_pinned_to_the_named_version() -> None:
    """The role's default names exactly the pinned version."""
    version = _defaults().get("rust_crates_pg_embed_version")
    assert version == PINNED_VERSION, (
        f"{CRATE} must be pinned to {PINNED_VERSION}, found {version!r}"
    )


def test_the_crate_is_not_also_in_the_unpinned_loop() -> None:
    """A second, unpinned install would reinstall whatever is latest, unverified."""
    tasks = load_yaml_tasks(ROLE / "tasks/main.yml")
    task = find_yaml_task(tasks, "Install Rust crates via cargo-binstall")
    names = typ.cast("dict[str, object]", task["df12.packaging.cargo_binstall"]).get(
        "names"
    )
    assert isinstance(names, list), "the binstall task must list crate names"
    assert CRATE not in typ.cast("list[str]", names), (
        f"{CRATE} must be installed only from its verified archive"
    )


def test_the_role_installs_through_the_verified_task_file() -> None:
    """main.yml imports the task file that checks the sidecar."""
    task = find_yaml_task(
        load_yaml_tasks(ROLE / "tasks/main.yml"),
        "Install the pinned, checksum-verified pg-embed-setup-unpriv",
    )
    assert task.get("ansible.builtin.import_tasks") == "pg_embed.yml", (
        "main.yml must import pg_embed.yml"
    )


def test_the_download_is_checked_against_the_sidecar() -> None:
    """The only download names the archive's own `.sha256` as its checksum."""
    block = find_yaml_task(
        load_yaml_tasks(ROLE / "tasks/pg_embed.yml"),
        "Install pg-embed-setup-unpriv from its verified release archive",
    )
    downloads = [
        task_module(task, "ansible.builtin.get_url")
        for task in typ.cast("list[dict[str, object]]", block["block"])
        if "ansible.builtin.get_url" in task
    ]
    assert len(downloads) == 1, "exactly one download must fetch the archive"
    (download,) = downloads
    assert download.get("checksum") == (
        "sha256:{{ rust_crates_pg_embed_archive_url }}.sha256"
    ), f"the download must be checked against the sidecar, found {download!r}"


def test_each_scenario_serves_the_fixture_release() -> None:
    """Both Molecule scenarios converge against the local release fixture."""
    for converge in SCENARIOS:
        plays = yaml.safe_load(converge.read_text("utf-8"))
        base = plays[0].get("vars", {}).get("rust_crates_pg_embed_release_base")
        assert base == FIXTURE_BASE, (
            f"{converge.relative_to(REPO_ROOT)} must point the release base at "
            f"{FIXTURE_BASE}, found {base!r}"
        )
