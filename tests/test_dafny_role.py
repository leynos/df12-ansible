"""Regression tests for the Dafny Ansible role."""

import typing as typ
from pathlib import Path

import pytest
import yaml
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks, task_module

REPO_ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = REPO_ROOT / "Makefile"
DAFNY_ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/dafny"
DAFNY_DEFAULTS = DAFNY_ROLE / "defaults/main.yml"
DAFNY_TASKS = DAFNY_ROLE / "tasks/main.yml"
DAFNY_VERIFY = DAFNY_ROLE / "molecule/rocky10/verify.yml"
DAFNY_UPDATE_VERIFY = DAFNY_ROLE / "molecule/rocky10-update/verify.yml"

INSTALL_BLOCK_NAME = "Ensure the pinned Dafny global tool is installed"
INSTALL_TASK_NAME = "Install Dafny as a pinned .NET global tool"
UPDATE_TASK_NAME = "Update Dafny to the pinned .NET global-tool version"
REPAIR_TASK_NAME = "Repair Dafny by updating the already-registered global tool"
ALREADY_INSTALLED_GUARD_NAME = "Fail unless dotnet reports Dafny is already installed"


def load_dafny_tasks() -> list[YamlTask]:
    """Load the Dafny role task list as structured YAML."""
    return load_yaml_tasks(DAFNY_TASKS)


@pytest.fixture(scope="module")
def dafny_tasks_cache() -> list[YamlTask]:
    """Return the parsed Dafny task list, loaded once per test module."""
    return load_dafny_tasks()


def test_dafny_role_defaults_pin_version_and_paths() -> None:
    """Ensure the role pins Dafny and links it into the managed user PATH."""
    defaults = yaml.safe_load(DAFNY_DEFAULTS.read_text(encoding="utf-8"))

    assert defaults["dafny_version"] == "4.11.0", "role must pin Dafny to 4.11.0"
    assert defaults["dafny_dotnet_path"] == "/usr/bin/dotnet", (
        "role must invoke the system dotnet at /usr/bin/dotnet"
    )
    assert defaults["dafny_executable_path"] == "{{ dafny_dotnet_tools_dir }}/dafny", (
        "role must resolve the Dafny executable under the dotnet tools dir"
    )
    assert (
        defaults["dafny_managed_link_path"] == "{{ ansible_env.HOME }}/.local/bin/dafny"
    ), "role must link Dafny into the managed ~/.local/bin PATH entry"
    assert (
        defaults["dafny_dotnet_environment"]["DOTNET_CLI_HOME"]
        == "{{ ansible_env.HOME }}"
    ), "shared dotnet environment must set DOTNET_CLI_HOME to the managed user home"


def test_dafny_install_command_uses_pinned_dotnet_global_tool(
    dafny_tasks_cache: list[YamlTask],
) -> None:
    """Ensure the role uses the supported NuGet global-tool install path."""
    install_task = find_yaml_task(dafny_tasks_cache, INSTALL_TASK_NAME)
    command = task_module(install_task, "ansible.builtin.command")

    assert command["argv"] == [
        "{{ dafny_dotnet_path }}",
        "tool",
        "install",
        "--global",
        "{{ dafny_package_name }}",
        "--version",
        "{{ dafny_version }}",
    ], "install task must call dotnet tool install with the pinned version"

    install_block = find_yaml_task(dafny_tasks_cache, INSTALL_BLOCK_NAME)
    assert install_block.get("when") == "dafny_should_install | bool", (
        "install block must be gated on dafny_should_install"
    )
    assert install_task["environment"] == "{{ dafny_dotnet_environment }}", (
        "install task must apply the shared dafny_dotnet_environment settings"
    )


def test_dafny_install_rescues_already_registered_tool(
    dafny_tasks_cache: list[YamlTask],
) -> None:
    """Ensure a missing shim over an already-registered tool self-repairs.

    When ``dotnet`` already has Dafny registered but the shim is missing, the
    install command reports "already installed"; the block's rescue must catch
    that and fall back to ``dotnet tool update`` rather than aborting the play.
    """
    install_block = find_yaml_task(dafny_tasks_cache, INSTALL_BLOCK_NAME)
    rescue = typ.cast("list[YamlTask]", install_block.get("rescue"))
    assert isinstance(rescue, list) and rescue, (
        "install block must define a rescue fallback for an already-registered tool"
    )

    guard = find_yaml_task(rescue, ALREADY_INSTALLED_GUARD_NAME)
    guard_config = task_module(guard, "ansible.builtin.assert")
    guard_conditions = typ.cast("list[str]", guard_config["that"])
    assert any("already installed" in condition for condition in guard_conditions), (
        "rescue must only recover from an 'already installed' dotnet failure"
    )

    repair_task = find_yaml_task(rescue, REPAIR_TASK_NAME)
    repair_command = task_module(repair_task, "ansible.builtin.command")
    assert repair_command["argv"] == [
        "{{ dafny_dotnet_path }}",
        "tool",
        "update",
        "--global",
        "{{ dafny_package_name }}",
        "--version",
        "{{ dafny_version }}",
    ], "rescue must repair Dafny by updating the pinned global tool"


def test_dafny_role_updates_wrong_existing_version(
    dafny_tasks_cache: list[YamlTask],
) -> None:
    """Ensure a wrong installed version triggers an exact-match repair."""
    version_task = find_yaml_task(dafny_tasks_cache, "Query installed Dafny version")
    extract_task = find_yaml_task(
        dafny_tasks_cache, "Extract the installed Dafny version token"
    )
    decision_task = find_yaml_task(
        dafny_tasks_cache, "Decide whether Dafny installation is required"
    )
    update_task = find_yaml_task(dafny_tasks_cache, UPDATE_TASK_NAME)

    assert version_task.get("failed_when") is False, (
        "version query must not fail the play on a nonzero rc"
    )
    assert version_task.get("check_mode") is False, (
        "dry runs must read the installed version before planning a repair"
    )
    extract = task_module(extract_task, "ansible.builtin.set_fact")
    assert "dafny_installed_version" in extract, (
        "role must extract the installed version token before comparing it"
    )

    set_fact = task_module(decision_task, "ansible.builtin.set_fact")
    assert "dafny_should_update" in set_fact, (
        "decision task must compute dafny_should_update"
    )
    should_update = typ.cast("str", set_fact["dafny_should_update"])
    assert "startswith" in should_update, (
        "version comparison must use an exact/boundary match on the pinned version"
    )
    assert " not in " not in should_update, (
        "version comparison must not use substring containment"
    )

    command = task_module(update_task, "ansible.builtin.command")
    assert command["argv"] == [
        "{{ dafny_dotnet_path }}",
        "tool",
        "update",
        "--global",
        "{{ dafny_package_name }}",
        "--version",
        "{{ dafny_version }}",
    ], "update task must call dotnet tool update with the pinned version"


@pytest.mark.parametrize(
    "task_name",
    [
        "Assert the Dafny version repair succeeded",
        "Assert Dafny global tool is executable",
        "Assert the installed Dafny matches the pinned version",
    ],
)
def test_dafny_defers_post_install_assertions_in_check_mode(
    dafny_tasks_cache: list[YamlTask], task_name: str
) -> None:
    """Dry runs cannot assert the results of skipped installation commands.

    Parameters
    ----------
    dafny_tasks_cache : list[YamlTask]
        Parsed Dafny role tasks.
    task_name : str
        Post-installation assertion that depends on applying the role.
    """
    task = find_yaml_task(dafny_tasks_cache, task_name)
    conditions = task.get("when")
    assert isinstance(conditions, (str, list)), "assertion must declare a condition"
    assert "not ansible_check_mode" in conditions, (
        "post-installation assertions must wait for an actual deployment"
    )


def test_dafny_role_verifies_installed_version_before_link(
    dafny_tasks_cache: list[YamlTask],
) -> None:
    """Ensure the role runs the installed Dafny and checks its version pre-link."""
    confirm_task = find_yaml_task(
        dafny_tasks_cache, "Confirm the installed Dafny reports its version"
    )
    command = task_module(confirm_task, "ansible.builtin.command")
    assert command["argv"] == ["{{ dafny_executable_path }}", "--version"], (
        "post-install check must run the resolved Dafny executable with --version"
    )

    assert_task = find_yaml_task(
        dafny_tasks_cache, "Assert the installed Dafny matches the pinned version"
    )
    conditions = " ".join(
        str(condition)
        for condition in typ.cast(
            "list[object]",
            typ.cast("dict[str, object]", assert_task["ansible.builtin.assert"])[
                "that"
            ],
        )
    )
    assert "rc == 0" in conditions, (
        "post-install assert must require a successful --version call"
    )
    assert "dafny_version" in conditions and "startswith" in conditions, (
        "post-install assert must match the pinned version family"
    )

    names = [task.get("name") for task in dafny_tasks_cache]
    assert names.index(
        "Assert the installed Dafny matches the pinned version"
    ) < names.index("Link Dafny into the managed user PATH"), (
        "version verification must run before the managed link is created"
    )


def test_dafny_role_links_executable_into_local_bin(
    dafny_tasks_cache: list[YamlTask],
) -> None:
    """Ensure shell users can run Dafny through the existing managed PATH."""
    link_task = find_yaml_task(
        dafny_tasks_cache, "Link Dafny into the managed user PATH"
    )
    file_config = task_module(link_task, "ansible.builtin.file")
    expected_link = {
        "src": "{{ dafny_executable_path }}",
        "dest": "{{ dafny_managed_link_path }}",
        "state": "link",
        "force": True,
    }

    assert file_config == expected_link, (
        "link task must force a symlink from the managed PATH to the dotnet tool"
    )


def test_dafny_role_has_rocky10_molecule_coverage() -> None:
    """Ensure Dafny role behaviour is covered by Rocky 10 scenarios."""
    molecule_root = DAFNY_ROLE / "molecule/rocky10"
    update_root = DAFNY_ROLE / "molecule/rocky10-update"

    for scenario_root in (molecule_root, update_root):
        assert (scenario_root / "molecule.yml").is_file(), (
            f"{scenario_root.name} scenario must define molecule.yml"
        )
        assert (scenario_root / "prepare.yml").is_file(), (
            f"{scenario_root.name} scenario must define prepare.yml"
        )
        assert (scenario_root / "converge.yml").is_file(), (
            f"{scenario_root.name} scenario must define converge.yml"
        )
        assert (scenario_root / "verify.yml").is_file(), (
            f"{scenario_root.name} scenario must define verify.yml"
        )

    makefile = MAKEFILE.read_text(encoding="utf-8")
    assert "cd ansible/ansible_collections/df12/workstation/roles/dafny" in makefile, (
        "Makefile must run the dafny role Molecule scenarios"
    )
    assert "rocky10-update" in makefile, (
        "Makefile must run the version-repair Molecule scenario"
    )


def test_dafny_molecule_verifies_pinned_global_tool_command() -> None:
    """Ensure Molecule checks the command that installs Dafny."""
    verify_content = DAFNY_VERIFY.read_text(encoding="utf-8")

    assert "dotnet_command_entries | length == 1" in verify_content, (
        "install scenario must assert exactly one dotnet command ran"
    )
    assert "['tool', 'install', '--global', 'dafny', '--version', '4.11.0']" in (
        verify_content
    ), "install scenario must assert the pinned dotnet tool install command"


def test_dafny_update_molecule_verifies_version_repair() -> None:
    """Ensure the version-repair scenario exercises the dotnet tool update path."""
    verify_content = DAFNY_UPDATE_VERIFY.read_text(encoding="utf-8")

    assert "dotnet_command_entries | length == 1" in verify_content, (
        "update scenario must assert exactly one dotnet command ran"
    )
    assert "['tool', 'update', '--global', 'dafny', '--version', '4.11.0']" in (
        verify_content
    ), "update scenario must assert the pinned dotnet tool update command"
