"""Run the agent_tools retired-skill tasks against real skills directories."""

from __future__ import annotations

import shutil
import typing as typ
from pathlib import Path

import yaml
from ansible_runner import interface
from conftest import REPO_ROOT
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
INCLUDE_TASK: typ.Final = "Retire superseded skill packs"
CONTENT: typ.Final = "old\n"
# `git rev-parse <commit>:<dir>` for a directory holding only SKILL.md above.
TREE: typ.Final = "6856623d4030a0d9dd2f132027873efd80b7075f"


def _pack(directory: Path, content: str) -> Path:
    """Write a one-file skill pack."""
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(content, encoding="utf-8")
    (directory / "SKILL.md").chmod(0o644)
    return directory


def _run(
    tmp_path: Path, home: Path, *, report: bool, retire: bool = True
) -> list[dict[str, object]]:
    """Run the role's include task, as written, and return each debug message.

    Returns
    -------
    list[dict]
        The messages of the report task, one per skills directory it names.
    """
    agents = [
        {"skills_dir": str(home / ".claude/skills"), "eligible": True},
        {"skills_dir": str(home / ".factory/skills"), "eligible": False},
    ]
    play = {
        "hosts": "localhost",
        "gather_facts": False,
        "vars": {
            "ansible_env": {"HOME": str(home)},
            "agent_tools_skill_agents": agents,
            "agent_tools_retired_skills": (
                [{"name": "old", "trees": [TREE]}] if retire else []
            ),
            "agent_tools_report_untracked_skills": report,
        },
        "tasks": [
            find_yaml_task(load_yaml_tasks(ROLE / "tasks/main.yml"), INCLUDE_TASK)
        ],
    }
    project = tmp_path / "runner/project"
    project.mkdir(parents=True)
    # Only this file is copied, so an include of any other name fails.
    shutil.copy(ROLE / "tasks/retired_skills.yml", project)
    (project / "playbook.yml").write_text(yaml.safe_dump([play]), encoding="utf-8")
    runner = interface.run(
        private_data_dir=str(tmp_path / "runner"),
        playbook="playbook.yml",
        inventory="localhost ansible_connection=local",
        envvars={
            "HOME": str(home),
            "ANSIBLE_COLLECTIONS_PATH": str(REPO_ROOT / "ansible/ansible_collections"),
            "ANSIBLE_HOME": str(tmp_path / ".ansible"),
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / ".ansible-tmp"),
        },
        quiet=True,
    )
    events = list(runner.events)
    assert runner.rc == 0, [event.get("stdout") for event in events]
    return [
        event["event_data"]["res"]["msg"]
        for event in events
        if event.get("event") == "runner_item_on_ok"
        and event["event_data"]["task"] == "Report skills left for the operator"
    ]


def test_retirement_covers_eligible_and_deepseek_roots_only(tmp_path: Path) -> None:
    """Unchanged copies go from managed directories; other skills stay."""
    home = tmp_path / "home"
    claude = _pack(home / ".claude/skills/old", CONTENT)
    deepseek = _pack(home / ".deepseek/skills/old", CONTENT)
    unmanaged = _pack(home / ".factory/skills/old", CONTENT)
    mine = _pack(home / ".claude/skills/mine", CONTENT)

    reports = _run(tmp_path, home, report=True)

    assert not claude.exists() and not deepseek.exists(), "old copies should go"
    assert unmanaged.is_dir(), "an ineligible agent's directory must be left"
    assert mine.is_dir(), "an untracked skill must be left"
    [report] = reports
    assert report["skills_dir"] == str(home / ".claude/skills"), report
    assert report["untracked"] == ["mine"], report
    assert report["retired_but_kept"] == [], report


def test_an_edited_copy_is_named_even_without_the_report(tmp_path: Path) -> None:
    """The operator hears of a retired skill that could not be removed."""
    home = tmp_path / "home"
    edited = _pack(home / ".claude/skills/old", "mine\n")
    _pack(home / ".claude/skills/other", CONTENT)

    reports = _run(tmp_path, home, report=False)

    assert edited.is_dir(), "an edited copy must survive"
    [report] = reports
    kept = [{"name": "old", "reason": "modified"}]
    assert report["retired_but_kept"] == kept, report
    assert report["untracked"] == [], report


def test_reporting_alone_runs_and_removes_nothing(tmp_path: Path) -> None:
    """An empty retirement list still produces the untracked report."""
    home = tmp_path / "home"
    old = _pack(home / ".claude/skills/old", CONTENT)

    reports = _run(tmp_path, home, report=True, retire=False)

    assert old.is_dir(), "an unlisted pack must survive"
    assert [report["untracked"] for report in reports] == [["old"]], reports


def test_the_role_leaves_retirement_off_by_default(tmp_path: Path) -> None:
    """Nothing is removed or listed unless the caller asks."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    home = tmp_path / "home"
    old = _pack(home / ".claude/skills/old", CONTENT)

    reports = _run(tmp_path, home, report=False, retire=False)

    assert defaults["agent_tools_retired_skills"] == [], "no pack is named by default"
    assert defaults["agent_tools_report_untracked_skills"] is False, (
        "reporting is opt-in"
    )
    assert old.is_dir(), "nothing may be removed"
    assert reports == [], reports
