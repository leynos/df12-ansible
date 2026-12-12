"""Keep the CodeGraph journal grant exactly the command sysdoctor documents.

The agent_tools role grants the owner one bounded ``journalctl`` read through a
sudoers drop-in, and the installed ``sysdoctor`` tool runs that read to report
CodeGraph indexing activity. The tool lives in its own repository, which pins
the command it issues and documents it as fixed. This module pins the other half:
the rendered grant must equal that documented command, with no wildcard.
"""

from __future__ import annotations

import typing as typ

from conftest import REPO_ROOT
from jinja2 import Environment, StrictUndefined
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_tasks,
    task_module,
    task_module_str,
)

ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
POLICY = ROLE / "tasks/codegraph_journal_access.yml"
# The command sysdoctor documents for CodeGraph journal access
# (leynos/sysdoctor, docs/users-guide.md, "Grant CodeGraph journal access"). A
# change to either side must change both.
DOCUMENTED_JOURNAL_COMMAND: typ.Final = (
    "/usr/bin/journalctl --system -u codegraph-engine.service "
    "--since -5min --no-pager -n 30 -o json"
)


def test_sudoers_permission_matches_the_documented_command() -> None:
    """Authorize only the command the installed tool documents and issues."""
    task = find_yaml_task(
        load_yaml_tasks(POLICY), "Install the bounded CodeGraph journal read permission"
    )
    rendered = (
        Environment(undefined=StrictUndefined)
        .from_string(task_module_str(task, "ansible.builtin.copy", "content"))
        .render(
            agent_tools_user="cgowner",
            agent_tools_codegraph_engine_unit="codegraph-engine.service",
        )
    )

    assert rendered.strip() == (
        f"cgowner ALL=(root) NOPASSWD: NOSETENV: {DOCUMENTED_JOURNAL_COMMAND}"
    ), "The sudoers argument match must exactly match the documented probe"
    assert "*" not in rendered, "Wildcards would permit broader journal access"


def test_sudoers_policy_is_validated_and_owned_by_root() -> None:
    """Validate syntax before installing a policy the owner cannot edit."""
    task = find_yaml_task(
        load_yaml_tasks(POLICY), "Install the bounded CodeGraph journal read permission"
    )
    copy = task_module(task, "ansible.builtin.copy")
    assert (copy["owner"], copy["group"], copy["mode"]) == ("root", "root", "0440"), (
        "The diagnostic owner must not be able to widen its permission"
    )
    assert copy["validate"] == "/usr/sbin/visudo -cf %s", (
        "Reject invalid policy atomically"
    )
    conditions = task["when"]
    assert isinstance(conditions, list), "Installation must retain each prerequisite"
    assert "agent_tools_manage_codegraph_daemon | bool" in conditions, (
        "Only a managed engine receives a managed journal permission"
    )
    assert (
        "not (ansible_check_mode and agent_tools_codegraph_sudoers_directory.changed)"
        in conditions
    ), "A dry run cannot copy into a directory it only predicts creating"


def test_engine_handoff_revokes_the_journal_permission() -> None:
    """Remove the privilege when engine management is handed off."""
    tasks = load_yaml_tasks(POLICY)
    install = find_yaml_task(
        tasks, "Install the bounded CodeGraph journal read permission"
    )
    remove = find_yaml_task(
        tasks, "Remove the CodeGraph journal read permission on hand-off"
    )
    assert task_module(remove, "ansible.builtin.file") == {
        "path": task_module_str(install, "ansible.builtin.copy", "dest"),
        "state": "absent",
    }, "Revoke precisely the file that granted the permission"
    assert remove["when"] == "not (agent_tools_manage_codegraph_daemon | bool)", (
        "Hand-off must revoke the diagnostic permission"
    )
