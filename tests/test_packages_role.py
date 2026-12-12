"""Contract tests for the packages role and its Rocky 10 verifier.

This module owns two contracts. The first is the role's mechanism: it installs
exactly the ``packages_dnf_packages`` the caller supplies, and nothing by
default. A site's own profile, with the ``git`` and ``python3-httpx`` packages
the ``coderabbit_cli`` role's vendored installer needs at converge time and the
names that must stay absent, is held by that site's own tests.
The second is the ordered ``packages_requested_dnf_tools`` vector in the
scenario's ``verify.yml``, pinned here as a literal so an accidental omission
from the scenario's profile cannot silently delete the check that proves the
name was installed.

``tests/test_packages_scenario_contract.py`` owns the structure of the verify
play, such as which modules it may use and which commands it may run.
``tests/test_packages_prepare_contract.py`` owns the prepare play's interpreter
binding; this module owns the values those plays are held to.
``tests/test_packages_requested_rpm_verification_behaviour.py`` runs the
shipped assertions themselves.

Tests parse the task YAML structurally rather than matching raw text, ensuring
assertion failures point to the correct module parameter rather than
incidental file content.
"""

import typing as typ
from pathlib import Path

import pytest
import yaml
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks, task_module

REPO_ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = REPO_ROOT / "Makefile"
PACKAGES_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/packages/tasks/main.yml"
)
PACKAGES_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/packages/defaults/main.yml"
)
PACKAGES_MOLECULE_CONVERGE = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/packages/molecule/rocky10/converge.yml"
)
PACKAGES_MOLECULE_VERIFY = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/packages/molecule/rocky10/verify.yml"
)

# The expected vector is named rather than inlined so the assertion reads as
# the contract it is: this whole list, in this order. An inline literal of this
# size obscures that and trips the DF12 `prefer-snapshot-assertion` rule, which
# a snapshot would satisfy only by hiding the ordering and the literal spelling
# (such as `tmt+provision-container`) these tests exist to pin.
PINNED_REQUESTED_DNF_TOOLS = [
    "ncdu",
    "valgrind",
    "bpftrace",
    "lsof",
    "iotop-c",
    "bat",
    "strace",
    "tcpdump",
    "lldb",
    "fzf",
    "perf",
    "bubblewrap",
    "python3-pyyaml",
    "dotnet-sdk-8.0",
    "clang-tools-extra",
    "cmake",
    "gtest-devel",
    "gmock-devel",
    "rpm-build",
    "mock",
    "rpminspect",
    "rpminspect-data-generic",
    "tmt",
    "tmt+provision-container",
    "ffmpeg-free",
]


def load_packages_tasks() -> list[YamlTask]:
    """Load the package role task list as structured YAML."""
    return load_yaml_tasks(PACKAGES_TASKS)


@pytest.fixture(scope="module")
def packages_tasks_cache() -> list[YamlTask]:
    """Return the parsed packages task list, loaded once per test module."""
    return load_packages_tasks()


def system_package_task(tasks: list[YamlTask]) -> YamlTask:
    """Return the structured RPM package installation task."""
    return find_yaml_task(tasks, "Install system packages (RPM)")


def dnf_config_manager_plugin_task(tasks: list[YamlTask]) -> YamlTask:
    """Return the DNF plugin prerequisite task."""
    return find_yaml_task(tasks, "Install DNF config-manager plugin")


class TestPackagesRoleContract:
    """Exercise the packages role contract."""

    def test_packages_install_dnf_config_manager_prerequisite(
        self,
        packages_tasks_cache: list[YamlTask],
    ) -> None:
        """Ensure CRB enablement has the required DNF plugin."""
        task = dnf_config_manager_plugin_task(packages_tasks_cache)
        dnf_config = task_module(task, "ansible.builtin.dnf")

        assert dnf_config.get("name") == ["dnf-plugins-core"], (
            "DNF config-manager prerequisite must install ['dnf-plugins-core'], got "
            f"{dnf_config.get('name')!r}"
        )
        assert dnf_config.get("state") == "present", (
            "DNF config-manager prerequisite must be present, got "
            f"{dnf_config.get('state')!r}"
        )
        assert task.get("become") is True, "DNF plugin prerequisite must escalate"

    def test_system_packages_come_from_the_caller(
        self,
        packages_tasks_cache: list[YamlTask],
    ) -> None:
        """Ensure the role installs the supplied list and ships none of its own."""
        task = system_package_task(packages_tasks_cache)
        dnf_config = task_module(task, "ansible.builtin.dnf")
        defaults = yaml.safe_load(PACKAGES_DEFAULTS.read_text(encoding="utf-8"))

        assert dnf_config.get("name") == "{{ packages_dnf_packages }}", (
            "system package task must install packages_dnf_packages, got "
            f"{dnf_config.get('name')!r}"
        )
        assert dnf_config.get("state") == "present", (
            "system package task must install packages with state: present"
        )
        assert task.get("become") is True, (
            "system package task must escalate privileges"
        )
        assert defaults == {"packages_dnf_packages": []}, (
            f"the role must install no packages by default; got {defaults!r}"
        )


class TestPackagesRoleMoleculeContract:
    """Exercise the packages role molecule contract."""

    def test_packages_role_has_rocky10_molecule_coverage(self) -> None:
        """Ensure DNF installs are exercised in a Rocky 10 Podman scenario."""
        molecule_root = (
            REPO_ROOT
            / "ansible/ansible_collections/df12/workstation/roles/packages/molecule/rocky10"
        )

        assert (molecule_root / "molecule.yml").is_file(), (
            "Molecule scenario needs molecule.yml"
        )
        assert (molecule_root / "prepare.yml").is_file(), (
            "Molecule scenario needs prepare.yml"
        )
        assert (molecule_root / "converge.yml").is_file(), (
            "Molecule scenario needs converge.yml"
        )
        assert (molecule_root / "verify.yml").is_file(), (
            "Molecule scenario needs verify.yml"
        )
        assert (
            "cd ansible/ansible_collections/df12/workstation/roles/packages"
            in MAKEFILE.read_text(encoding="utf-8")
        ), "Makefile must run the packages Rocky 10 Molecule scenario"

    def test_packages_molecule_verifies_requested_rpm_tools(
        self,
        packages_tasks_cache: list[YamlTask],
    ) -> None:
        """Ensure Rocky 10 Molecule coverage checks the requested RPMs.

        The vector is pinned as an ordered literal that the verification play
        owns, so it stays independent of the scenario's install profile:
        dropping a name from ``converge.yml`` must not silently delete the check
        that proves the name was installed. Order matters because the verification
        reports missing names in vector order, and repeated names would report
        the same absence twice.
        """
        tasks = load_yaml_tasks(PACKAGES_MOLECULE_VERIFY)
        play = tasks[0]
        assert isinstance(play, dict), "packages verify play must be a mapping"
        variables = typ.cast("dict[str, object]", play.get("vars"))
        assert isinstance(variables, dict), "packages verify play must define vars"
        requested_tools = variables.get("packages_requested_dnf_tools")
        assert isinstance(requested_tools, list), (
            "packages verify play must list requested DNF tools"
        )

        assert requested_tools == PINNED_REQUESTED_DNF_TOOLS, (
            "packages verify play must keep its ordered requested-tool vector"
        )
        assert len(requested_tools) == len(set(requested_tools)), (
            "packages verify play must not repeat a requested tool"
        )
        assert not [
            name
            for name in requested_tools
            if not isinstance(name, str) or "{{" in name or "{%" in name
        ], "the requested-tool vector must be literal, never templated"
        converge_play = load_yaml_tasks(PACKAGES_MOLECULE_CONVERGE)[0]
        converge_vars = typ.cast("dict[str, object]", converge_play.get("vars"))
        installed = converge_vars.get("packages_dnf_packages")
        assert isinstance(installed, list), (
            "packages converge play must supply the package profile"
        )
        assert not set(requested_tools) - set(installed), (
            "packages verify play must only request tools the converge installs"
        )
