"""Contract tests for the ``lody_diagnostics`` role's Rocky 10 Molecule scenario.

The scenario installs sysdoctor from GitHub inside a container, so it runs only
through ``make test-podman``. These tests give fast structural cover: the
scenario is registered, isolated, and its verification names each outcome the
role promises, so a change cannot silently stop exercising one of them.
"""

from __future__ import annotations

import pytest
from conftest import REPO_ROOT
from molecule_scenario_contract import (
    assert_follows_collection_conventions,
    assert_isolated_by_instance_suffix,
    assert_plays_leave_the_default_pin,
    assert_registered_once,
    scenario_yaml,
    task_names,
)
from test_yaml_task_utils import load_yaml_tasks

ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/lody_diagnostics"
SCENARIO = ROLE / "molecule/rocky10"
TARGET = "molecule-scenario-lody-diagnostics-rocky10"

# Each outcome the role promises has one named verification task; a scenario
# that dropped the task would pass without proving the outcome.
REQUIRED_VERIFICATION = (
    "Require the upgrade from the copied files",
    "Require the console scripts to be uv's links",
    "Require the copied modules to be gone",
    "Require the installed commands to be the pinned tool",
    "Require the Lody commands to be installed and running",
    "Require the Lody modules to stay installed",
    "Require check mode to change nothing on a current host",
    "Require an invalid revision to fail before the host changes",
    "Require a failed install to keep the previous commands",
    "Require check mode to report the install without making it",
    "Require the fresh install to be pinned",
    "Require the second run to change nothing",
)


def test_scenario_is_registered_once() -> None:
    """The public Makefile schedules the scenario exactly once."""
    assert_registered_once(TARGET)


def test_scenario_declares_the_collection_scenario_conventions() -> None:
    """Collection scenarios skip prerun, use Galaxy's path option, list collections."""
    assert_follows_collection_conventions(SCENARIO)


def test_scenario_is_isolated_by_instance_suffix() -> None:
    """The platform name and the persistent fact cache carry the instance suffix."""
    assert_isolated_by_instance_suffix(SCENARIO)


def test_scenario_installs_the_role_default_pin() -> None:
    """No playbook overrides the pin, so the role default is what is proved."""
    assert_plays_leave_the_default_pin(
        SCENARIO, "lody_diagnostics_sysdoctor_rev", ("converge.yml", "prepare.yml")
    )


def test_scenario_plants_the_copied_files_before_the_first_converge() -> None:
    """Prepare plants the earlier layout, so the first converge is the upgrade."""
    names = task_names(SCENARIO, "prepare.yml")
    planted = {
        str(task.get("name"))
        for task in load_yaml_tasks(SCENARIO / "tasks/plant_copied.yml")
    }

    assert "Plant the earlier copied install" in names, "prepare must plant the files"
    assert {"Plant the copied launchers", "Plant the copied modules"} <= planted, (
        "the planted layout is the launchers and the modules"
    )


def test_scenario_runs_on_a_plain_container() -> None:
    """The role writes no unit, so the platform needs no init system."""
    platform = scenario_yaml(SCENARIO, "molecule.yml")["platforms"][0]

    assert "systemd" not in platform, "no unit is installed, so systemd is not needed"
    assert "rockylinux" in platform["image"], "scenarios use Rocky Linux 10"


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
