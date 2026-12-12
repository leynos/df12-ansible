"""Guard infrastructure dry-run plans and installers against invalid pins."""

import typing as typ
from pathlib import Path

import pytest
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_tasks,
    task_module,
)

ROLE_TASKS = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/infra_tools/tasks/main.yml"
)


def _tool_task_names(tool: str) -> tuple[str, ...]:
    """Return one tool's production task names in their required order."""
    return (
        f"Check whether the {tool} executable is present",
        f"Check the installed {tool} version",
        f"Refuse an unreadable {tool} version during a dry run",
        f"Assert a pinned {tool} build exists for this architecture",
        f"Report the planned {tool} installation",
        f"Install {tool} from a pinned, checksummed release",
    )


def _assert_guard_is_not_installed_only(
    tasks: list[YamlTask], guard_name: str, install_name: str
) -> None:
    """Require the pin guard outside the archive-installer block."""
    installer = find_yaml_task(tasks, install_name)
    assert all(
        task.get("name") != guard_name for task in iter_yaml_tasks([installer])
    ), "pin validation must also gate the dry-run plan, not only the installer"


@pytest.mark.parametrize("tool", ["TFLint", "Conftest"])
def test_pin_validation_precedes_the_plan_and_installer(tool: str) -> None:
    """Pin validation runs after probing and before planning or installing.

    Parameters
    ----------
    tool : str
        Pinned infrastructure tool whose task order is checked.
    """
    key = tool.lower()
    tasks = load_yaml_tasks(ROLE_TASKS)
    names = [typ.cast("str", task.get("name")) for task in tasks]
    expected = _tool_task_names(tool)
    start = names.index(expected[0])
    assert tuple(names[start : start + len(expected)]) == expected, (
        "the probe, pin validation, plan and installer must stay consecutive"
    )
    assertion = find_yaml_task(tasks, expected[3])
    expected_when = (
        f"infra_tools_{key}_version not in "
        f"(infra_tools_{key}_check.stdout | default(''))"
    )
    assert assertion.get("when") == [expected_when], (
        "pin validation must run in both modes whenever installation is needed"
    )
    assert task_module(assertion, "ansible.builtin.assert").get("that") == [
        f"infra_tools_{key}_arch | length > 0",
        f"infra_tools_{key}_checksum | length > 0",
    ], "pin validation must reject a missing architecture or checksum"
    _assert_guard_is_not_installed_only(tasks, expected[3], expected[5])


@pytest.mark.parametrize("tool", ["TFLint", "Conftest"])
def test_archive_installation_skips_check_mode(tool: str) -> None:
    """Dry runs must not consume a path from the skipped tempfile module.

    Parameters
    ----------
    tool : str
        Pinned infrastructure tool whose installer needs a staging directory.
    """
    tasks = load_yaml_tasks(ROLE_TASKS)
    install = find_yaml_task(
        tasks, f"Install {tool} from a pinned, checksummed release"
    )
    install_conditions = install.get("when")
    assert isinstance(install_conditions, list), "installer must declare conditions"
    assert "not ansible_check_mode" in install_conditions, (
        "a dry run must not use an absent staging path"
    )
    probe = find_yaml_task(tasks, f"Check the installed {tool} version")
    assert probe.get("check_mode") is False, "dry runs must read installed versions"
    report = find_yaml_task(tasks, f"Report the planned {tool} installation")
    report_conditions = report.get("when")
    assert isinstance(report_conditions, list), "planning report must have conditions"
    assert "ansible_check_mode" in report_conditions, (
        "planning reports must be restricted to dry runs"
    )
    assert report.get("changed_when") is True, "a planned installation is a change"
