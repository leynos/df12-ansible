"""Static security contracts for the coderabbit_cli ACL guard.

These tests parse the role's YAML and evaluate its ``when`` clauses. They live
apart from the role-wiring module so each file owns one responsibility and
stays inside the Pylint module-size ceiling.
"""

from __future__ import annotations

import pytest
from coderabbit_cli_test_utils import CODERABBIT_TASKS
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_tasks,
    task_fires,
    task_module,
)

AUTH_TASK = "Run CodeRabbit CLI auth login"


def role_tasks() -> list[YamlTask]:
    """Return the role's flattened task list."""
    return load_yaml_tasks(CODERABBIT_TASKS)


ACL_CLEAR_TASK = "Clear inherited default ACLs on .coderabbit"
ACL_PROBE_TASK = (
    "Probe .coderabbit ACL inheritance (writes and deletes a temporary file)"
)
ACL_REPROBE_TASK = (
    "Re-probe .coderabbit ACL inheritance (writes and deletes a temporary file)"
)
ACL_FAIL_TASK = "Fail when .coderabbit still grants group or other access"
ACL_PROBE_SCRIPT = CODERABBIT_TASKS.parent.parent / "files/acl_probe.sh"


def test_coderabbit_cli_role_guards_against_inherited_default_acls() -> None:
    """Security invariant: a default ACL must not defeat the restrictive umask.

    ``chmod`` sets a directory's access ACL but leaves its default ACL alone,
    and a default ACL overrides ``umask`` for files created inside it. The role
    must therefore probe the inheritance, clear it, and probe again before it
    authenticates.
    """
    tasks = list(iter_yaml_tasks(role_tasks()))
    names = [task.get("name") for task in tasks]
    clear_argv = task_module(
        find_yaml_task(tasks, ACL_CLEAR_TASK), "ansible.builtin.command"
    ).get("argv")
    probe_cmd = task_module(
        find_yaml_task(tasks, ACL_PROBE_TASK), "ansible.builtin.script"
    ).get("cmd")
    reprobe_cmd = task_module(
        find_yaml_task(tasks, ACL_REPROBE_TASK), "ansible.builtin.script"
    ).get("cmd")
    fail_message = task_module(
        find_yaml_task(tasks, ACL_FAIL_TASK), "ansible.builtin.fail"
    ).get("msg")
    script = ACL_PROBE_SCRIPT.read_text(encoding="utf-8")

    assert isinstance(clear_argv, list), "the ACL clear must use an argv list"
    assert "setfacl --remove-default" in clear_argv[2], (
        "the guard must clear inherited default ACL entries from the auth directory"
    )
    for command in (probe_cmd, reprobe_cmd):
        assert (
            isinstance(command, str)
            and "files/acl_probe.sh" in command
            and ".acl-probe" in command
        ), "both probes must run the shared probe script against .acl-probe"
    missing = [
        marker
        for marker in ("umask 077", "set -C", "coderabbit-cli-auth-acl")
        if marker not in script
    ]
    assert not missing, (
        "the probe script must keep its restrictive umask, its exclusive "
        f"creation and its diagnostics; missing {missing}"
    )
    assert names.index(ACL_CLEAR_TASK) < names.index(AUTH_TASK), (
        "the ACL guard must clear inherited defaults before authentication"
    )
    assert names.index(ACL_PROBE_TASK) < names.index(ACL_CLEAR_TASK), (
        "the first probe must report whether clearing has anything to do"
    )
    assert names.index(ACL_REPROBE_TASK) < names.index(AUTH_TASK), (
        "the second probe must prove the directory mode before authentication"
    )
    assert isinstance(fail_message, str) and "setfacl" in fail_message, (
        "a refused directory must tell the operator how to clear the default ACL"
    )


@pytest.mark.parametrize(
    ("mode", "should_fire"),
    [
        pytest.param("0600", False, id="owner-only-file"),
        pytest.param("0700", False, id="owner-only-directory"),
        pytest.param("0400", False, id="owner-read-only"),
        pytest.param("0664", True, id="group-and-other-readable"),
        pytest.param("0640", True, id="group-readable"),
        pytest.param("0604", True, id="other-readable"),
        pytest.param("0660", True, id="group-readable-writable"),
        pytest.param("0602", True, id="other-writable"),
        pytest.param("0000", True, id="zero-mode-is-unproven"),
        pytest.param("0060", True, id="group-only"),
    ],
)
def test_coderabbit_cli_role_rejects_group_or_other_acl_probe_modes(
    mode: str, should_fire: bool
) -> None:
    """The ACL gate must fire exactly when the probe file was not private."""
    fail_task = find_yaml_task(role_tasks(), ACL_FAIL_TASK)
    variables = {"coderabbit_cli_acl_probe_after": {"stdout": f"{mode} path"}}

    assert task_fires(fail_task, variables) is should_fire, (
        f"probe mode {mode} must {'refuse' if should_fire else 'accept'} the "
        "auth directory"
    )


@settings(max_examples=100, deadline=None)
@given(st.integers(min_value=0, max_value=0o777))
def test_coderabbit_cli_role_acl_gate_fires_for_every_mode(mode: int) -> None:
    """The ACL gate must fire for every mode with group or other bits set.

    A mutant that tests only one permission class, or tests the wrong lane,
    fails at least one generated value.
    """
    fail_task = find_yaml_task(role_tasks(), ACL_FAIL_TASK)
    variables = {"coderabbit_cli_acl_probe_after": {"stdout": f"{mode:04o} path"}}

    assert task_fires(fail_task, variables) is bool(mode == 0 or mode & 0o077), (
        f"probe mode {mode:04o} must fire when group or other bits are set, "
        "and a zero measurement must refuse as unproven"
    )


def test_coderabbit_cli_role_acl_gate_exhausts_every_mode() -> None:
    """Every mode from 0000 to 0777 must reach the documented decision."""
    fail_task = find_yaml_task(role_tasks(), ACL_FAIL_TASK)

    for mode in range(0o1000):
        variables = {"coderabbit_cli_acl_probe_after": {"stdout": f"{mode:04o} path"}}
        expected = bool(mode == 0 or mode & 0o077)
        assert task_fires(fail_task, variables) is expected, (
            f"probe mode {mode:04o} must "
            f"{'refuse' if expected else 'accept'} the auth directory"
        )
