"""Behaviour tests for the owner-manager refresh in shared Lody storage.

The storage entry point restarts the owner's ``user@<uid>.service`` once when
that manager is running without the ``lody`` group. The role decides this by
comparing the group's GID with the manager's ``/proc`` group list.
``ansible.cfg`` enables native Jinja types, under which the recorded GID is an
integer while the group list is strings. A comparison that ignored that would
restart the owner's whole user manager on every converge, which is the blast
radius the dedicated engine exists to remove. These tests run the role's own
expression through ``ansible-playbook`` with native types, because a plain
Jinja evaluation would not reproduce the integer.
"""

import base64
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from lody_storage_task_utils import block_task as _block_task
from test_yaml_task_utils import task_module

DECISION_TASK = "Record whether the owner manager can already see the Lody group"
FACT = "agent_tools_lody_owner_manager_has_lody"
LODY_GID = "985"
PLAYBOOK_TIMEOUT_SECONDS = 120


def _decision_expression() -> str:
    """Return the role's own expression for the has-``lody`` decision."""
    task = _block_task(DECISION_TASK)
    return str(task_module(task, "ansible.builtin.set_fact")[FACT])


def _decide(tmp_path: Path, groups_line: str) -> object:
    """Run the decision under native Jinja for a manager with *groups_line*."""
    status = f"Name:\tsystemd\nGroups:\t{groups_line}\n"
    playbook = tmp_path / "decide.yml"
    playbook.write_text(
        textwrap.dedent(
            f"""\
            - hosts: localhost
              gather_facts: false
              vars:
                agent_tools_lody_owner_manager_status:
                  content: {json.dumps(base64.b64encode(status.encode()).decode())}
              tasks:
                # Recorded as the role records it, from a string-valued fact.
                - ansible.builtin.set_fact:
                    agent_tools_lody_lody_gid: "{{{{ {LODY_GID!r} }}}}"
                # The case the role's cast guards: prove it is really reached.
                - ansible.builtin.assert:
                    that: agent_tools_lody_lody_gid is integer
                    fail_msg: native Jinja types must record the GID as an integer
                - ansible.builtin.set_fact:
                    {FACT}: {json.dumps(_decision_expression())}
                # A file rather than the `json` stdout callback, which lives in
                # `ansible.posix` and is not part of ansible-core.
                - ansible.builtin.copy:
                    dest: {json.dumps(str(tmp_path / "result.json"))}
                    content: "{{{{ {FACT} | to_json }}}}"
                    mode: "0600"
            """
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ansible.cli.playbook",
            "-i",
            "localhost,",
            "-c",
            "local",
            str(playbook),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=PLAYBOOK_TIMEOUT_SECONDS,
        env={
            **os.environ,
            "ANSIBLE_JINJA2_NATIVE": "True",
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "ansible-local"),
            "ANSIBLE_CONFIG": str(tmp_path / "ansible.cfg"),
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("groups_line", "expected"),
    [
        pytest.param(f"10 {LODY_GID} 1000", True, id="member"),
        pytest.param("10 1000", False, id="not-a-member"),
        pytest.param(f"10 {LODY_GID}0", False, id="longer-gid-is-not-a-match"),
    ],
)
def test_manager_refresh_reads_the_group_list_correctly(
    tmp_path: Path, groups_line: str, expected: object
) -> None:
    """The decision must be true exactly when the manager carries the GID."""
    (tmp_path / "ansible.cfg").write_text("[defaults]\n", encoding="utf-8")
    assert _decide(tmp_path, groups_line) is expected, (
        f"has-lody must be {expected} for groups {groups_line!r}"
    )
