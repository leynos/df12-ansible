"""Behavioural tests for the agent_tools Molecule skill layout verification.

The static wiring tests pin the task graph; these tests execute the verifier's
own layout module and assertion tasks through ansible-runner against
localhost. They prove the complete expected matrix reaches one read-only
module call, that the correlated assertions accept a real tree, and that each
common provisioning defect fails loudly with the offending path.
"""

from __future__ import annotations

import collections.abc as cabc
import shutil
import typing as typ
from pathlib import Path

import pytest
import yaml
from agent_tools_skill_layout_expectations import RELATIVE_PAIRS
from ansible_runner import interface
from conftest import REPO_ROOT
from test_yaml_task_utils import load_yaml_tasks, play_tasks

VERIFY_PLAYBOOK = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10/verify.yml"
)

LAYOUT_TASK = "Observe the deployed skill layout in one read-only module call"
COMPLETE_TASK = "Assert every expected skill target was observed without an error"
DIRECTORY_TASK = "Assert every configured skill directory is a real directory"
MARKER_TASK = "Assert every installed skill has a regular SKILL.md marker"
TASK_NAMES = (LAYOUT_TASK, COMPLETE_TASK, DIRECTORY_TASK, MARKER_TASK)


def _layout_tasks() -> list[dict[str, object]]:
    """Return the verifier's layout module and assertion tasks in play order.

    The tasks are selected in the playbook's own order and then checked
    against the production contract, so a reordered or missing task fails here
    rather than passing on a list rebuilt in the expected order.

    Returns
    -------
    list[dict]
        The production task mappings, unchanged, in playbook order.
    """
    tasks = [
        task for task in play_tasks(VERIFY_PLAYBOOK) if task.get("name") in TASK_NAMES
    ]
    names = tuple(task.get("name") for task in tasks)
    assert names == TASK_NAMES, (
        "the verifier must observe the layout before asserting on the result, "
        f"found {names!r}"
    )
    return tasks


def _playbook(home: Path) -> list[dict[str, object]]:
    """Return a play that runs the verifier's layout tasks against *home*.

    Returns
    -------
    list[dict]
        A single localhost play carrying the verify play's declared variables.
    """
    play = load_yaml_tasks(VERIFY_PLAYBOOK)[0]
    variables = play.get("vars")
    assert isinstance(variables, dict), "the verify play must declare variables"
    return [
        {
            "name": "Verify the agent skill layout matrix",
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {
                **typ.cast("dict[str, object]", variables),
                "ansible_env": {"HOME": str(home)},
            },
            "tasks": _layout_tasks(),
        }
    ]


def _build_tree(home: Path) -> None:
    """Create every independently expected skill and marker beneath *home*."""
    for root, name in RELATIVE_PAIRS:
        skill = home / root / name
        skill.mkdir(parents=True, exist_ok=True)
        (skill / "SKILL.md").write_text("---\n", encoding="utf-8")


def _run(
    tmp_path: Path, home: Path, *, check: bool = False
) -> tuple[int, list[dict[str, object]]]:
    """Run the layout tasks for *home* through Ansible Runner.

    Returns
    -------
    tuple[int, list[dict]]
        The runner return code and its event dictionaries.
    """
    private_data_dir = tmp_path / ("runner-check" if check else "runner")
    project_dir = private_data_dir / "project"
    project_dir.mkdir(parents=True)
    (project_dir / "playbook.yml").write_text(
        yaml.safe_dump(_playbook(home)), encoding="utf-8"
    )
    runner = interface.run(
        private_data_dir=str(private_data_dir),
        playbook="playbook.yml",
        inventory="localhost ansible_connection=local",
        cmdline="--check" if check else None,
        envvars={
            "HOME": str(home),
            "ANSIBLE_COLLECTIONS_PATH": str(REPO_ROOT / "ansible/ansible_collections"),
            "ANSIBLE_HOME": str(tmp_path / ".ansible"),
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / ".ansible-tmp"),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_RETRY_FILES_ENABLED": "0",
        },
        quiet=True,
    )
    events = [
        typ.cast("dict[str, object]", event)
        for event in runner.events
        if isinstance(event, dict)
    ]
    return runner.rc, events


def _task_events(
    events: list[dict[str, object]], task_name: str
) -> list[dict[str, object]]:
    """Return every runner event belonging to *task_name*.

    Returns
    -------
    list[dict]
        Events whose ``event_data.task`` equals *task_name*.
    """
    return [
        event
        for event in events
        if typ.cast("dict[str, object]", event.get("event_data", {})).get("task")
        == task_name
    ]


def _result_messages(result: object) -> cabc.Iterator[str]:
    """Yield every diagnostic message in a task result.

    A looped assertion reports one aggregated failure plus a per-item result
    for the item that failed, so the useful message is nested below
    ``results``.

    Yields
    ------
    str
        The result's own message and those of its looped items.
    """
    if not isinstance(result, dict):
        return
    yield str(result.get("msg", ""))
    items = result.get("results")
    if isinstance(items, list):
        for item in items:
            yield from _result_messages(item)


def _failure_messages(events: list[dict[str, object]]) -> str:
    """Concatenate the ``msg`` fields of every failed-task event.

    Returns
    -------
    str
        Whitespace-normalised failure text for diagnostic assertions.
    """
    messages: list[str] = []
    for event in events:
        if event.get("event") != "runner_on_failed":
            continue
        event_data = typ.cast("dict[str, object]", event["event_data"])
        messages.extend(_result_messages(event_data.get("res")))
    return " ".join(" ".join(messages).split())


def _module_result(events: list[dict[str, object]]) -> dict[str, object]:
    """Return the single successful layout module result.

    Returns
    -------
    dict
        The ``res`` mapping of the one ``runner_on_ok`` event for the module.
    """
    terminal_events = {"runner_on_failed", "runner_on_ok", "runner_on_skipped"}
    module_events = [
        event
        for event in _task_events(events, LAYOUT_TASK)
        if event.get("event") in terminal_events
    ]
    assert [event["event"] for event in module_events] == ["runner_on_ok"], (
        "the layout module must run exactly once and succeed, "
        f"found {[event['event'] for event in module_events]!r}"
    )
    event_data = typ.cast("dict[str, object]", module_events[0]["event_data"])
    return typ.cast("dict[str, object]", event_data["res"])


def _break_directory(home: Path) -> Path:
    """Remove one expected skill directory entirely.

    Returns
    -------
    Path
        The removed directory, which the failure must name.
    """
    skill = home / RELATIVE_PAIRS[0][0] / RELATIVE_PAIRS[0][1]
    shutil.rmtree(skill)
    return skill


def _break_marker_with_directory(home: Path) -> Path:
    """Replace one marker with a directory of the same name.

    Returns
    -------
    Path
        The marker path, which the failure must name.
    """
    marker = home / RELATIVE_PAIRS[-1][0] / RELATIVE_PAIRS[-1][1] / "SKILL.md"
    marker.unlink()
    marker.mkdir()
    return marker


def _break_marker_with_symlink(home: Path) -> Path:
    """Replace one marker with a symlink to a real file.

    Returns
    -------
    Path
        The marker path, which the failure must name.
    """
    marker = home / RELATIVE_PAIRS[9][0] / RELATIVE_PAIRS[9][1] / "SKILL.md"
    marker.unlink()
    target = home / "marker-target.md"
    target.write_text("not a skill\n", encoding="utf-8")
    marker.symlink_to(target)
    return marker


BREAKAGES: dict[str, tuple[cabc.Callable[[Path], Path], str]] = {
    "missing-directory": (_break_directory, DIRECTORY_TASK),
    "marker-is-directory": (_break_marker_with_directory, MARKER_TASK),
    "marker-is-symlink": (_break_marker_with_symlink, MARKER_TASK),
}


def test_complete_matrix_reaches_one_read_only_module_call(tmp_path: Path) -> None:
    """A provisioned tree passes every assertion from one module call."""
    home = tmp_path / "home"
    _build_tree(home)

    rc, events = _run(tmp_path, home)

    assert rc == 0, f"the layout tasks must converge: {_failure_messages(events)}"
    result = _module_result(events)
    targets = typ.cast("list[dict[str, object]]", result["targets"])
    observed = {(typ.cast("str", item["root"]), item["name"]) for item in targets}
    expected = {(str(home / root), name) for root, name in RELATIVE_PAIRS}
    assert result["changed"] is False, "the observation must never report a change"
    assert len(targets) == len(RELATIVE_PAIRS) == 40, (
        "one module call must return every expected target"
    )
    assert observed == expected, "the module must observe exactly the expected matrix"
    assert all(
        typ.cast("dict[str, object]", item["directory"])["state"] == "present"
        and typ.cast("dict[str, object]", item["marker"])["type"] == "file"
        for item in targets
    ), "every provisioned skill must report a real directory and regular marker"


def test_complete_matrix_passes_in_check_mode(tmp_path: Path) -> None:
    """Check mode observes the tree without changing the reported outcome."""
    home = tmp_path / "home"
    _build_tree(home)

    rc, events = _run(tmp_path, home, check=True)

    assert rc == 0, f"check mode must converge: {_failure_messages(events)}"
    assert _module_result(events)["changed"] is False, (
        "check mode must still report no change"
    )


@pytest.mark.parametrize("case", sorted(BREAKAGES))
def test_provisioning_defects_fail_with_the_offending_path(
    tmp_path: Path, case: str
) -> None:
    """Each common layout defect fails its assertion and names the path."""
    mutate, expected_task = BREAKAGES[case]
    home = tmp_path / "home"
    _build_tree(home)
    offending = mutate(home)

    rc, events = _run(tmp_path, home)

    assert rc != 0, f"{case} must fail the verifier, not pass silently"
    assert str(offending) in _failure_messages(events), (
        f"{case} must report the offending path {str(offending)!r}; "
        f"failures were {_failure_messages(events)!r}"
    )
    failing_tasks = [
        typ.cast("dict[str, object]", event["event_data"]).get("task")
        for event in events
        if event.get("event") == "runner_on_failed"
    ]
    assert expected_task in failing_tasks, (
        f"{case} must fail the {expected_task!r} assertion, "
        f"but failed {failing_tasks!r}"
    )
