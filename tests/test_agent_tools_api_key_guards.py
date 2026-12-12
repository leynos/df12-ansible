"""Hold the Firecrawl and DeepSeek keys to fail-closed behaviour (EP-M4, D16).

Before the role took its credentials as arguments, an absent Firecrawl or
DeepSeek key failed the play with an undefined variable at the task that needed
it. The role keeps failing there, but with an assertion that names the argument.
Only the goose provider keys and the Lody token mean "absent, so skip".

These tests execute the real assertion tasks from ``tasks/main.yml`` with
ansible-runner, so the ``when`` guards and the failure message are observed, not
read as text.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ
from pathlib import Path

import pytest
import yaml
from ansible_runner import interface
from conftest import REPO_ROOT
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

if typ.TYPE_CHECKING:
    import collections.abc as cabc

MAIN_TASKS: typ.Final = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
FIRECRAWL_TASK: typ.Final = (
    "Require the Firecrawl API key for the Firecrawl MCP servers"
)
DEEPSEEK_TASK: typ.Final = "Require the DeepSeek API key for the Factory Droid models"
PROVIDED_VALUE: typ.Final = "ak-test-value-4d2b7e"
DROID_ENABLED: typ.Final = {
    "agent_tools_factory_droid_requested": True,
    "agent_tools_configure_factory_droid_runtime": True,
    "agent_tools_run_runtime_config": True,
}


def _run_task(
    tmp_path: Path, task_name: str, extravars: dict[str, object]
) -> tuple[str, str]:
    """Run one task of the role through ansible-runner.

    Returns
    -------
    tuple[str, str]
        The runner status and its concatenated stdout.
    """
    task = find_yaml_task(load_yaml_tasks(MAIN_TASKS), task_name)
    playbook = [
        {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "tasks": [task],
        }
    ]
    project = tmp_path / "project"
    project.mkdir()
    (project / "play.yml").write_text(yaml.safe_dump(playbook), encoding="utf-8")
    inventory = tmp_path / "inventory"
    inventory.mkdir()
    (inventory / "hosts").write_text("localhost ansible_connection=local\n")
    runner = interface.run(
        private_data_dir=str(tmp_path),
        playbook="play.yml",
        inventory=str(inventory / "hosts"),
        extravars=extravars,
        quiet=True,
    )
    stdout = "\n".join(
        str(event.get("stdout", ""))
        for event in runner.events
        if isinstance(event, dict)
    )
    return str(runner.status), stdout


@dc.dataclass(frozen=True, slots=True)
class KeyCase:
    """One fail-closed key: its assertion task, argument and enabling variables."""

    task_name: str
    argument: str
    enabled: cabc.Mapping[str, object]


CASES: typ.Final = {
    "firecrawl": KeyCase(
        FIRECRAWL_TASK,
        "agent_tools_firecrawl_api_key",
        {"agent_tools_run_runtime_config": True},
    ),
    "deepseek": KeyCase(DEEPSEEK_TASK, "agent_tools_deepseek_api_key", DROID_ENABLED),
}


@pytest.fixture(params=sorted(CASES))
def case(request: pytest.FixtureRequest) -> KeyCase:
    """Provide each fail-closed key case in turn."""
    return CASES[typ.cast("str", request.param)]


def test_a_present_key_passes_without_printing_it(
    tmp_path: Path, case: KeyCase
) -> None:
    """Verify a non-empty key lets the role continue and is never echoed."""
    status, stdout = _run_task(
        tmp_path, case.task_name, {**case.enabled, case.argument: PROVIDED_VALUE}
    )

    assert status == "successful", f"a supplied key must pass:\n{stdout}"
    assert PROVIDED_VALUE not in stdout, "the key must not appear in task output"


@pytest.mark.parametrize("value", ["", None], ids=["empty", "unset"])
def test_an_absent_key_fails_naming_the_argument(
    tmp_path: Path, case: KeyCase, value: str | None
) -> None:
    """Verify an empty or unset key fails with the argument's name."""
    extravars = dict(case.enabled)
    if value is not None:
        extravars[case.argument] = value
    status, stdout = _run_task(tmp_path, case.task_name, extravars)

    assert status == "failed", f"an absent key must fail the role:\n{stdout}"
    assert f"{case.argument} is required" in stdout, (
        f"the failure must name {case.argument}:\n{stdout}"
    )


def test_the_deepseek_check_applies_only_when_droid_models_are_configured(
    tmp_path: Path,
) -> None:
    """Verify an absent DeepSeek key is tolerated while Droid is not requested."""
    status, stdout = _run_task(
        tmp_path,
        DEEPSEEK_TASK,
        {**DROID_ENABLED, "agent_tools_factory_droid_requested": False},
    )

    assert status == "successful", f"no Droid, no DeepSeek key needed:\n{stdout}"


def test_the_checks_precede_the_first_task_that_needs_each_key() -> None:
    """Verify each assertion sits immediately before the task it protects."""
    names = [str(task.get("name")) for task in load_yaml_tasks(MAIN_TASKS)]

    assert names.index(FIRECRAWL_TASK) + 1 == names.index(
        "Configure Codex CLI Firecrawl MCP server"
    ), "the Firecrawl check must sit directly before the first Firecrawl task"
    assert names.index(DEEPSEEK_TASK) + 1 == names.index(
        "Configure Factory Droid DeepSeek custom models"
    ), "the DeepSeek check must sit directly before the Droid model task"
