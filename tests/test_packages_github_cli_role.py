"""Role-level contract for the packages role's upstream GitHub CLI install.

``gh`` comes from GitHub's own RPM repository with a pinned signing key, and
nothing here may name a site: the tests read only the role directory, so the
role stays movable. ``tests/test_packages_github_cli_site.py`` owns the
assertions that read ``ansible/site.yml``.
"""

import typing as typ
from pathlib import Path

import pytest
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    leaf_strings,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

ROLE = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/packages"
)
GITHUB_CLI_TASKS = ROLE / "tasks/github_cli.yml"
MAIN_TASKS = ROLE / "tasks/main.yml"
DEFAULTS = ROLE / "defaults/main.yml"
ARGUMENT_SPECS = ROLE / "meta/argument_specs.yml"
# Fingerprints from https://github.com/cli/cli/blob/trunk/docs/install_linux.md.
DOCUMENTED_FINGERPRINTS = [
    "2C6106201985B60E6C7AC87323F3D4EA75716059",
    "7F38BBB59D064DBCB3D84D725612B36462313325",
]
DOCUMENTED_KEY_SHA256 = (
    "cec6e9ed82d3949ca5f4428cc968b41ef5e7416cb3653cdfc2a421977663bbfd"
)


@pytest.fixture(scope="module")
def github_cli_tasks() -> list[YamlTask]:
    """Return the parsed GitHub CLI task file."""
    return load_yaml_tasks(GITHUB_CLI_TASKS)


@pytest.fixture(scope="module")
def defaults() -> dict[str, object]:
    """Return the role defaults."""
    return load_yaml_mapping(DEFAULTS)


def test_gh_is_not_in_the_general_rpm_list(defaults: dict[str, object]) -> None:
    """The general package task must not select gh from whichever repo wins."""
    task = find_yaml_task(load_yaml_tasks(MAIN_TASKS), "Install system packages (RPM)")
    names = task_module(task, "ansible.builtin.dnf")["name"]
    # The list belongs to the caller; the role ships none, so it ships no gh.
    assert names == "{{ packages_dnf_packages }}", (
        "the RPM task must pass the caller's list"
    )
    assert defaults["packages_dnf_packages"] == [], (
        "gh must come from its own upstream-pinned task, not a bundled list"
    )


def test_main_imports_the_github_cli_tasks() -> None:
    """The role entry point must run the dedicated gh tasks."""
    task = find_yaml_task(load_yaml_tasks(MAIN_TASKS), "Install GitHub CLI")
    assert task["ansible.builtin.import_tasks"] == "github_cli.yml", (
        "the role must import tasks/github_cli.yml"
    )


def test_defaults_pin_the_documented_key_and_minimum(
    defaults: dict[str, object],
) -> None:
    """The defaults carry the documented fingerprints, checksum and minimum."""
    assert defaults["packages_gh_minimum_version"] == "2.105.0", (
        "minimum must be 2.105.0"
    )
    assert defaults["packages_gh_key_fingerprints"] == DOCUMENTED_FINGERPRINTS, (
        "fingerprints must match the vendor's documentation"
    )
    assert defaults["packages_gh_key_sha256"] == DOCUMENTED_KEY_SHA256, (
        "key checksum must match the vendor's documentation"
    )
    assert defaults["packages_gh_manage_upstream"] is True, "upstream is the default"


def test_key_download_is_checksummed(github_cli_tasks: list[YamlTask]) -> None:
    """The key is only kept when it matches the published SHA-256."""
    task = find_yaml_task(github_cli_tasks, "Download the GitHub CLI signing key")
    args = task_module(task, "ansible.builtin.get_url")
    assert args["checksum"] == "sha256:{{ packages_gh_key_sha256 }}", (
        "the key download must be pinned by checksum"
    )
    assert task["become"] is True, "the key is written under /etc"


def test_key_import_verifies_a_fingerprint_from_the_verified_file(
    github_cli_tasks: list[YamlTask],
) -> None:
    """rpm_key reads the checked local copy and verifies a fingerprint."""
    task = find_yaml_task(github_cli_tasks, "Import GitHub CLI signing key")
    args = task_module(task, "ansible.builtin.rpm_key")
    assert args["key"] == "{{ packages_gh_key_path }}", "import the verified file"
    assert args["fingerprint"] == "{{ packages_gh_key_fingerprints[:1] }}", (
        "rpm_key can only read the first block, so it must verify that fingerprint"
    )


def test_repository_keeps_signature_checking_on(
    github_cli_tasks: list[YamlTask],
) -> None:
    """The repository verifies package signatures, as the vendor documents."""
    task = find_yaml_task(github_cli_tasks, "Add GitHub CLI repository")
    args = task_module(task, "ansible.builtin.yum_repository")
    assert args["gpgcheck"] is True, "gpgcheck must stay enabled"
    assert args["gpgkey"] == "file://{{ packages_gh_key_path }}", (
        "the repository must trust the verified key file"
    )
    assert args["enabled"] is True, "the repository must be enabled"
    assert args.get("repo_gpgcheck") is None, (
        "the vendor's repo file does not enable repo_gpgcheck"
    )


def test_gh_install_is_scoped_to_the_upstream_repository(
    github_cli_tasks: list[YamlTask],
) -> None:
    """The gh transaction excludes EPEL and enables only the upstream repo."""
    task = find_yaml_task(
        github_cli_tasks, "Install gh at or above the minimum version"
    )
    args = task_module(task, "ansible.builtin.dnf")
    assert args["name"] == "gh >= {{ packages_gh_minimum_version }}", (
        "the install must carry the version policy"
    )
    assert args["disablerepo"] == "epel*", "EPEL must be excluded from this task"
    assert args["enablerepo"] == "{{ packages_gh_repository_id }}", (
        "only the upstream repository may be enabled for this task"
    )
    assert args["state"] == "present", "present keeps the task idempotent"


def test_unavailable_upstream_fails_instead_of_falling_back(
    github_cli_tasks: list[YamlTask],
) -> None:
    """A dnf failure becomes an explicit failure that names the no-EPEL rule."""
    task = find_yaml_task(github_cli_tasks, "Fail because upstream gh is unavailable")
    message = typ.cast("str", task_module(task, "ansible.builtin.fail")["msg"])
    assert "EPEL is deliberately not used as a fallback" in message, (
        "the failure must say that EPEL is not a fallback"
    )


def test_installed_gh_is_asserted_for_count_version_and_provenance(
    github_cli_tasks: list[YamlTask],
) -> None:
    """The role checks the installed package, not just the dnf outcome."""
    task = find_yaml_task(
        github_cli_tasks, "Assert a single gh package at or above the minimum version"
    )
    conditions = typ.cast(
        "list[str]", task_module(task, "ansible.builtin.assert")["that"]
    )
    assert [" ".join(c.split()) for c in conditions] == [
        "packages_gh_installed.rc == 0",
        "packages_gh_installed.stdout_lines | length == 1",
        (
            "packages_gh_installed.stdout_lines[0].split('|')[0] is "
            "version(packages_gh_minimum_version, '>=')"
        ),
        (
            "( packages_gh_signing_key_ids"
            " | select('in', packages_gh_installed.stdout_lines[0])"
            " | list | length ) > 0"
        ),
        "packages_gh_installed_origin.rc == 0",
        "packages_gh_installed_origin.stdout_lines == [packages_gh_repository_id]",
    ], "count, version, signing key and repository origin must all be asserted"


def test_a_gh_from_another_source_is_replaced_by_distro_sync(
    github_cli_tasks: list[YamlTask],
) -> None:
    """A foreign gh is switched to gh-cli with EPEL disabled for the sync."""
    task = find_yaml_task(
        github_cli_tasks,
        "Replace a gh installed from another source with the gh-cli build",
    )
    argv = typ.cast("list[str]", task_module(task, "ansible.builtin.command")["argv"])
    assert argv == [
        "dnf",
        "--assumeyes",
        "--disablerepo=epel*",
        "--enablerepo={{ packages_gh_repository_id }}",
        "distro-sync",
        "gh",
    ], "the switch must be one distro-sync scoped to the upstream repository"
    assert task["when"] == [
        "packages_gh_is_observable | bool",
        "packages_gh_has_foreign_signature | bool",
    ], "only a gh signed by another source is distro-synced"


def test_installed_origin_is_read_from_the_dnf_history(
    github_cli_tasks: list[YamlTask],
) -> None:
    """The repository a gh came from is queried as root, as dnf records it."""
    task = find_yaml_task(github_cli_tasks, "Query the installed gh origin")
    argv = typ.cast("list[str]", task_module(task, "ansible.builtin.command")["argv"])
    assert argv == [
        "dnf",
        "repoquery",
        "--installed",
        "--queryformat",
        "%{from_repo}\\n",
        "gh",
    ], "from_repo is the field dnf fills with gh-cli, @commandline or epel"
    assert task["become"] is True, "the dnf history is read as root"
    assert task["check_mode"] is False, "a read-only query runs in a dry run too"


def test_a_gh_from_another_origin_is_reinstalled_from_gh_cli(
    github_cli_tasks: list[YamlTask],
) -> None:
    """A GitHub-signed gh from elsewhere is reinstalled, since distro-sync is a no-op."""
    task = find_yaml_task(
        github_cli_tasks,
        "Reinstall a gh from another origin from the gh-cli repository",
    )
    argv = typ.cast("list[str]", task_module(task, "ansible.builtin.command")["argv"])
    assert argv == [
        "dnf",
        "--assumeyes",
        "--disablerepo=epel*",
        "--enablerepo={{ packages_gh_repository_id }}",
        "reinstall",
        "gh",
    ], "the same build must be fetched again from the upstream repository"
    assert task["when"] == [
        "packages_gh_is_observable | bool",
        "packages_gh_has_foreign_origin | bool",
        "not (packages_gh_has_foreign_signature | bool)",
    ], "the reinstall covers only what distro-sync leaves alone"


def test_foreign_origin_is_a_third_party_origin_of_a_readable_package(
    github_cli_tasks: list[YamlTask],
) -> None:
    """Origin counts only for an installed gh whose origin dnf reported."""
    task = find_yaml_task(
        github_cli_tasks,
        "Record whether the installed gh came from another repository",
    )
    facts = typ.cast("dict[str, str]", task_module(task, "ansible.builtin.set_fact"))
    assert " ".join(facts["packages_gh_has_foreign_origin"].split()) == (
        "{{ packages_gh_signature.rc == 0 and packages_gh_origin.rc == 0 "
        "and packages_gh_origin.stdout_lines != [packages_gh_repository_id] }}"
    ), "origin must differ from gh-cli only when both queries succeeded"


def test_missing_signing_keys_are_imported_from_the_verified_file(
    github_cli_tasks: list[YamlTask],
) -> None:
    """Any published key absent from the keyring is imported, not just the first."""
    task = find_yaml_task(
        github_cli_tasks, "Import the remaining GitHub CLI signing keys"
    )
    argv = typ.cast("list[str]", task_module(task, "ansible.builtin.command")["argv"])
    assert argv == ["rpm", "--import", "{{ packages_gh_key_path }}"], (
        "the import must read only the checksummed key file"
    )
    assert task["when"] == [
        "packages_gh_is_observable | bool",
        "packages_gh_missing_keys | length > 0",
    ], "the import must run exactly when a published key is missing"


def test_role_never_touches_user_gh_configuration() -> None:
    """No role file reads or writes ~/.config/gh or authentication state."""
    # Comments may say so; only what a task would execute is under test.
    tasks = load_yaml_tasks(GITHUB_CLI_TASKS) + load_yaml_tasks(MAIN_TASKS)
    text = "\n".join(leaf_strings(list(iter_yaml_tasks(tasks))))
    assert ".config/gh" not in text, "tasks must not touch user gh configuration"
    assert "gh auth" not in text, "tasks must not touch gh authentication"


def test_role_is_free_of_site_and_owner_references() -> None:
    """The role stays movable: no owner or site-variable reads.

    Host names are the boundary guard's check (``make public-boundary``); a
    test that spelled one out would put it in a public file.
    """
    for path in ROLE.rglob("*"):
        if path.is_dir() or "molecule" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for forbidden in ("df12.net", "owner_user", "dev_env_", "/home/"):
            assert forbidden not in text, f"{forbidden!r} in {path}"


def test_argument_specs_cover_every_default(defaults: dict[str, object]) -> None:
    """Each default is documented in both entry points' argument specs."""
    specs = typ.cast(
        "dict[str, dict[str, dict[str, object]]]",
        load_yaml_mapping(ARGUMENT_SPECS)["argument_specs"],
    )
    for entry_point in ("main", "github_cli"):
        options = specs[entry_point]["options"]
        assert set(options) == set(defaults), (
            f"{entry_point} argument spec must document every default"
        )
