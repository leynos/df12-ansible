"""Contract tests for the ``rust_glancer`` role's Rocky 10 Molecule scenario.

The scenario runs through ``make test-podman``. These tests give fast
structural cover: the scenario is registered and isolated, and its
verification names each outcome the role promises, so a change cannot silently
stop exercising one of them.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from molecule_scenario_contract import (
    assert_follows_collection_conventions,
    assert_isolated_by_instance_suffix,
    assert_registered_once,
    scenario_yaml,
    task_names,
)
from test_yaml_task_utils import iter_yaml_tasks, load_yaml_tasks, play_tasks

ROLE = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/rust_glancer"
)
SCENARIO = ROLE / "molecule/rocky10"
TARGET = "molecule-scenario-rust-glancer-rocky10"

# Each outcome the issue asks the scenario to cover has named verification
# tasks; a scenario that dropped one would pass without proving the outcome.
REQUIRED_VERIFICATION = (
    # first install
    "Assert the executable is installed with the pinned release's version",
    "Assert the marketplace and plugin files are what Claude Code reads",
    "Assert the settings register and enable Rust Glancer and keep everything else",
    "Assert rust-src went to the named toolchains and no others",
    # an upgrade must not disturb a running server
    "Assert the upgrade installed a new file and left the open one intact",
    "Assert the second run changes nothing",
    # checksum failure with the existing install and settings intact
    "Assert the run failed on the checksum and changed nothing",
    "Assert the failed checksum added rust-src to no toolchain",
    # the configuration directory is the user's
    "Assert the existing modes were kept",
    "Assert a directory the role creates is private",
    # the executable's directory is the user's
    "Assert the existing executable directory kept its mode",
    "Assert a directory the role creates is mode 0755",
    # rollback to rust-analyzer, and back
    "Assert rust-analyzer is back, Rust Glancer is off and nothing else moved",
    "Assert the second rollback changes nothing",
    "Assert the switch is reversible and the executable was not replaced",
    # entries the user never had
    "Assert the rollback left the settings alone",
    "Assert Rust Glancer is on and the rust-analyzer entries are explicitly off",
    "Assert the rollback created nothing",
    # Rust Glancer must be the only Rust language server
    "Assert every rust-analyzer plugin is off and the record keeps what it was",
    "Assert the unidentified plugin stopped the run before anything changed",
    "Assert every plugin that serves Rust is off and the others are untouched",
    "Assert rollback enabled what the user had enabled, and forgot the record",
    "Assert rollback removed the entries it wrote and enabled nothing",
    # a hand-made layout is adopted
    "Assert the layout was adopted, not rebuilt",
    "Assert the second run reports no change",
    "Assert the check run succeeded and wrote nothing",
    # settings the role cannot edit, and the audited checksum
    "Assert the settings were refused and left untouched",
    "Assert the download was verified against the pinned digest and refused",
    # refusals and the inert default
    "Assert that no refusal asked rustup to add anything",
    "Assert the default provider is inert",
)
CASE_FILES = (
    "tasks/case_first_install.yml",
    "tasks/case_upgrade.yml",
    "tasks/case_checksum_failure.yml",
    "tasks/case_refusals.yml",
    "tasks/refusal.yml",
    "tasks/case_rollback.yml",
    "tasks/case_absent_entries.yml",
    "tasks/case_config_dir_mode.yml",
    "tasks/case_executable_dir_mode.yml",
    "tasks/case_displacement.yml",
    "tasks/case_pilot_layout.yml",
    "tasks/case_settings_refusals.yml",
    "tasks/settings_refusal.yml",
    "tasks/case_pinned_checksum.yml",
)


def _verified_names() -> set[str]:
    """Return every task name verify.yml and its case files define."""
    names: set[str] = set()
    for case in CASE_FILES:
        names |= task_names(SCENARIO, case)
    return names


def _tasks_named(name: str) -> list[dict[str, object]]:
    """Return every task of that name in the verify.yml case files."""
    found: list[dict[str, object]] = []
    for case in CASE_FILES:
        found.extend(
            task
            for task in iter_yaml_tasks(load_yaml_tasks(SCENARIO / case))
            if task.get("name") == name
        )
    return found


def test_scenario_is_registered_once() -> None:
    """The public Makefile schedules the scenario exactly once."""
    assert_registered_once(TARGET)


def test_scenario_declares_the_collection_scenario_conventions() -> None:
    """Collection scenarios skip prerun, use Galaxy's path option, list collections."""
    assert_follows_collection_conventions(SCENARIO)


def test_scenario_is_isolated_by_instance_suffix() -> None:
    """The platform name and the persistent fact cache carry the instance suffix."""
    assert_isolated_by_instance_suffix(SCENARIO)


def test_scenario_needs_no_network_or_systemd() -> None:
    """The container is a plain sleeping image: the role needs neither."""
    platform = scenario_yaml(SCENARIO, "molecule.yml")["platforms"][0]

    assert platform["command"] == "/usr/bin/sleep infinity", (
        "the role installs a file and edits settings, so no init system is needed"
    )
    assert "systemd" not in platform, "no service is managed, so no systemd"


@pytest.mark.parametrize("name", REQUIRED_VERIFICATION)
def test_verification_names_each_promised_outcome(name: str) -> None:
    """Every promised outcome has a verification task of that name.

    Parameters
    ----------
    name : str
        The name of one outcome the scenario promises to verify.
    """
    assert name in _verified_names(), f"{name!r} is not verified"


@pytest.mark.parametrize(
    "name", [n for n in REQUIRED_VERIFICATION if n.startswith("Assert")]
)
def test_each_assertion_task_asserts_something(name: str) -> None:
    """A verification task named for an outcome must be an assert with conditions.

    Parameters
    ----------
    name : str
        The name of one verification task the scenario promises.
    """
    tasks = _tasks_named(name)

    assert tasks, f"{name!r} is not defined"
    for task in tasks:
        arguments = task.get("ansible.builtin.assert")
        assert isinstance(arguments, dict), f"{name!r} must use ansible.builtin.assert"
        assert arguments.get("that"), f"{name!r} must state what it asserts"


def test_verify_runs_every_case_file() -> None:
    """verify.yml includes each case file, so none is silently orphaned."""
    included = {
        str(task.get("ansible.builtin.include_tasks"))
        for task in play_tasks(SCENARIO / "verify.yml")
    }

    assert {
        f"tasks/{name}"
        for name in (
            "case_first_install.yml",
            "case_upgrade.yml",
            "case_checksum_failure.yml",
            "case_refusals.yml",
            "case_rollback.yml",
            "case_absent_entries.yml",
            "case_config_dir_mode.yml",
            "case_executable_dir_mode.yml",
            "case_displacement.yml",
            "case_pilot_layout.yml",
            "case_settings_refusals.yml",
            "case_pinned_checksum.yml",
            "case_helper_removed.yml",
        )
    } == included, "verify.yml must include exactly the case files"


def test_converge_overrides_only_the_download_not_the_checks() -> None:
    """The scenario swaps the mirror and checksum, and nothing the role verifies."""
    text = (SCENARIO / "tasks/fixture_vars.yml").read_text(encoding="utf-8")

    assert "rust_glancer_download_base_url: file:///srv/glancer-mirror" in text, (
        "the fixture must serve releases from the local mirror"
    )
    assert "rust_glancer_sha256" in text, "the fixture supplies its own checksum"
    assert "rust_glancer_sha256" not in (SCENARIO / "converge.yml").read_text(
        encoding="utf-8"
    ), "converge must take its checksum from the fixture helper, as every case does"


def test_verification_names_are_not_vacuous() -> None:
    """Negative control: a name nothing defines is reported missing."""
    assert "Assert something the scenario never checks" not in _verified_names(), (
        "the name lookup accepts anything"
    )
