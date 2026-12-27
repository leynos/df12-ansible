"""Contract tests for the ``rust_cleanup`` role's Rocky 10 Molecule scenario.

The scenario installs the standalone tool from GitHub inside a container, so it
runs only through ``make test-podman``. These tests give fast structural cover:
the scenario is registered, isolated, and its verification names each outcome
the role promises, so a change cannot silently stop exercising one of them.
"""

from __future__ import annotations

import typing as typ
from pathlib import PurePosixPath

import pytest
from molecule_scenario_contract import (
    assert_follows_collection_conventions,
    assert_isolated_by_instance_suffix,
    assert_plays_leave_the_default_pin,
    assert_registered_once,
    scenario_yaml,
    task_names,
)
from rust_cleanup_role_support import ROLE
from test_yaml_task_utils import iter_yaml_tasks, play_tasks

SCENARIO = ROLE / "molecule/rocky10"
TARGET = "molecule-scenario-rust-cleanup-rocky10"

# Each outcome the role promises has one named verification task; a scenario
# that dropped the task would pass without proving the outcome.
REQUIRED_VERIFICATION = (
    "Require the upgrade from the copied-source install",
    "Require the copied source tree to be gone",
    "Require the installed command to be the pinned tool",
    "Require the second run to change nothing",
    "Require check mode to change nothing on a current host",
    "Require the fresh install to be pinned",
    "Require an invalid revision to fail before the host changes",
    "Require a failed install to keep the previous entry point",
    "Require the dry run to remove nothing",
    "Require the dry run to list the eligible tree",
    "Require the sweep to reclaim the eligible tree",
    "Require the sweep to preserve the active tree",
    "Require the lease shim to replace rustup's proxy without rewriting rustup",
    "Require Cargo to run under a lease before it starts",
    "Require a command that writes no build tree to skip the lease",
    "Require a refused command to run unleased and say so",
    "Require a second lease run to change nothing",
    "Require a toolchain install to leave the shim in place",
    "Require an install with another rustup home to relink the proxy",
    "Require the sweep to repair what that install replaced",
    "Require the sweep to put the shim back and say so",
    "Require a foreign entry to be left and reported",
    "Require switching the lease off to restore rustup's proxy",
    "Require a real toolchain install to leave the shim in place",
    "Require the real proxy to be replaced by the shim again",
)


def _yaml(name: str) -> dict[str, typ.Any]:
    """Load one scenario YAML mapping."""
    return scenario_yaml(SCENARIO, name)


def test_scenario_is_registered_once() -> None:
    """The public Makefile schedules the scenario exactly once."""
    assert_registered_once(TARGET)


def test_scenario_declares_the_collection_scenario_conventions() -> None:
    """Collection scenarios skip prerun, use Galaxy's path option, list collections."""
    assert_follows_collection_conventions(SCENARIO)


def test_scenario_is_isolated_by_instance_suffix() -> None:
    """The platform name and the persistent fact cache carry the instance suffix."""
    assert_isolated_by_instance_suffix(SCENARIO)


def test_scenario_boots_systemd_for_the_user_units() -> None:
    """The role enables a user timer, so the platform runs systemd as PID 1."""
    platform = _yaml("molecule.yml")["platforms"][0]

    assert platform["systemd"] == "always", (
        "the contract does not hold: platform['systemd'] == 'always'"
    )
    assert platform["command"] == "/usr/sbin/init", (
        "the contract does not hold: platform['command'] == '/usr/sbin/init'"
    )
    assert "ubi-init" in platform["image"], (
        "the contract does not hold: 'ubi-init' in platform['image']"
    )


def test_scenario_installs_the_role_default_pin() -> None:
    """Neither playbook overrides the pin, so the role default is what is proved."""
    assert_plays_leave_the_default_pin(
        SCENARIO, "rust_cleanup_package_rev", ("converge.yml", "prepare.yml")
    )


def test_scenario_plants_a_real_copied_source_install() -> None:
    """Prepare installs the earlier layout with uv, not a handwritten receipt."""
    tasks = list(iter_yaml_tasks(play_tasks(SCENARIO / "prepare.yml")))
    names = [str(task.get("name")) for task in tasks]

    assert "Plant the earlier copied-source install" in names, (
        "the contract does not hold: 'Plant the earlier copied-source install' in names"
    )
    planted = next(
        task
        for task in tasks
        if task["name"] == "Plant the earlier copied-source install"
    )
    argv = typ.cast(
        "list[str]",
        typ.cast("dict[str, object]", planted["ansible.builtin.command"])["argv"],
    )
    assert argv[1:3] == ["tool", "install"], (
        "the contract does not hold: argv[1:3] == ['tool', 'install']"
    )
    assert argv[-1] == "/root/.local/src/rust-cleanup", (
        "the contract does not hold: argv[-1] == '/root/.local/src/rust-cleanup'"
    )


@pytest.mark.parametrize("name", REQUIRED_VERIFICATION)
def test_verification_names_each_promised_outcome(name: str) -> None:
    """Every promised outcome has a verification task of that name."""
    assert name in task_names(SCENARIO, "verify.yml"), f"{name!r} is not verified"


def test_verification_names_are_not_vacuous() -> None:
    """Negative control: a name nothing defines is reported missing."""
    names = task_names(SCENARIO, "verify.yml")

    assert "Require something the scenario never checks" not in names, (
        "the name lookup accepts anything"
    )
    assert REQUIRED_VERIFICATION, "the required list must not be empty"


def test_the_installer_is_run_under_its_own_name() -> None:
    """``rustup-init`` chooses what to be from its file name, so it keeps it."""
    tasks = list(iter_yaml_tasks(play_tasks(SCENARIO / "verify.yml")))
    downloads = [
        typ.cast("dict[str, str]", task["ansible.builtin.get_url"])
        for task in tasks
        if "ansible.builtin.get_url" in task
    ]
    (installer,) = [
        download["dest"]
        for download in downloads
        if download["url"].rstrip().endswith("/rustup-init")
    ]
    commands = [
        typ.cast("dict[str, list[str]]", task["ansible.builtin.command"]).get("argv")
        for task in tasks
        if "ansible.builtin.command" in task
    ]

    assert PurePosixPath(installer).name == "rustup-init", installer
    assert [argv[0] for argv in commands if argv and "rustup-init" in argv[0]] == [
        installer
    ], "the downloaded installer is not what the scenario runs"
