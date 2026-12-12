"""Contract tests for the user-manager refresh in ``df12.buildlimits``.

The role harnesses exercise the behaviour; these tests pin the wiring a
scenario cannot show cheaply: the order of grant and recovery, the activation
gate, which managers are replaced, the drain and readiness order, check mode,
bounded diagnostics and the units a recovery may touch.
"""

from __future__ import annotations

import typing as typ

from test_buildlimits_roles import COLLECTION, _tasks


def _mapping(value: object) -> dict[str, object]:
    """Narrow a parsed YAML mapping for subscripting.

    Returns
    -------
    dict[str, object]
        The same mapping, typed for its keys.
    """
    assert isinstance(value, dict), value
    return typ.cast("dict[str, object]", value)


# The inspection arguments are named so the assertion reads as the contract it
# is: every analysis root is passed through, and the group is the private
# variable the grant writes. An inline literal of this size would trip the DF12
# `prefer-snapshot-assertion` rule, which a snapshot would satisfy only by
# hiding the field names this test pins.
INSPECTION_ARGUMENTS = {
    "user": "{{ item }}",
    "group": "{{ guildmaster_client_group }}",
    "proc_root": "{{ guildmaster_analysis_roots.proc_root }}",
    "linger_root": "{{ guildmaster_analysis_roots.linger_root }}",
    "runtime_root": "{{ guildmaster_analysis_roots.runtime_root }}",
    "query_timeout": "{{ guildmaster_client_manager_timeout }}",
}


def test_the_client_grant_precedes_every_manager_action() -> None:
    """A manager can only be stale after the grant, so the grant comes first."""
    tasks = _tasks("guildmaster", "clients.yml")
    names = [str(task.get("name")) for task in tasks]
    grant = names.index("Authorise client accounts to open the token device")
    refresh = names.index("Refresh a stale user manager")
    assert grant < refresh, names
    assert tasks[refresh]["when"] == [
        "guildmaster_activate | bool",
        "guildmaster_clients | length > 0",
    ], "recovery belongs to the enabled path and needs someone to inspect"
    includes = [
        task.get("ansible.builtin.include_tasks")
        for task in tasks
        if "ansible.builtin.include_tasks" in task
    ]
    assert includes == ["client_managers.yml"], includes


def test_recovery_never_decides_from_the_grants_changed_result() -> None:
    """A previous failed converge may already have granted the group."""
    texts = [
        (COLLECTION / "roles/guildmaster/tasks" / name).read_text(encoding="utf-8")
        for name in ("clients.yml", "client_managers.yml", "client_manager_refresh.yml")
    ]
    combined = "\n".join(texts)
    assert "user_manager_info" in combined, "the decision reads process credentials"
    assert "register: guildmaster_client_grant" not in combined, (
        "the grant's result must not reach the decision"
    )
    for text in texts:
        for line in text.splitlines():
            if ".changed" in line:
                assert "changed_when" in line, (
                    "a grant result must never decide a replacement: " + line.strip()
                )
    tasks = _tasks("guildmaster", "client_managers.yml")
    inspect = next(
        task
        for task in tasks
        if task.get("name") == "Inspect each client's user manager"
    )
    assert inspect["check_mode"] is False, "the query is read-only and must run"
    assert inspect["df12.buildlimits.user_manager_info"] == INSPECTION_ARGUMENTS, (
        inspect
    )


def test_only_a_stale_manager_is_restarted_and_only_once() -> None:
    """The restart list holds stale managers only, and the task is reached once."""
    tasks = _tasks("guildmaster", "client_managers.yml")
    names = [str(task.get("name")) for task in tasks]
    refresh = next(
        task
        for task in tasks
        if task.get("name")
        == "Refresh the user managers whose credentials lack the device group"
    )
    started = next(
        task
        for task in tasks
        if task.get("name") == "Start a stopped lingering user manager"
    )
    started_loop = str(started["loop"])
    assert "selectattr('stale')" in str(refresh["loop"]), refresh
    assert _mapping(refresh["vars"])["guildmaster_client_manager_state"] == (
        "restarted"
    ), refresh
    assert _mapping(started["vars"])["guildmaster_client_manager_state"] == (
        "started"
    ), started
    assert "rejectattr('manager_running')" in started_loop, started
    assert "'linger_enabled'" in started_loop or (
        "selectattr('linger_enabled')" in started_loop
    ), "only a lingering account can keep a started manager running"
    assert "selectattr('account_member')" in started_loop, (
        "a manager without account membership cannot hold the group"
    )
    stale_list = names.count(
        "Refresh the user managers whose credentials lack the device group"
    )
    assert stale_list == 1, "the stale list is reached exactly once per converge"
    assert names.count("Start a stopped lingering user manager") == 1, (
        "the stopped-manager list is reached exactly once per converge"
    )


def test_manager_replacement_drains_before_it_replaces() -> None:
    """The drain, replacement and restoration order is the contract."""
    tasks = _tasks("guildmaster", "client_manager_refresh.yml")
    names = [str(task.get("name")) for task in tasks]
    expected = [
        "Read the pool before replacing a manager",
        "Read which configured user units are running",
        "Stop the running user units, which drains their work",
        "Require the drained units to stay out of their running state",
        "Wait until nothing holds the token device",
        "Replace the user manager that lacks the device group",
        "Wait for the replacement manager to hold the device group",
        "Wait for the replacement manager's private socket",
        "Prove the replacement manager answers through systemctl --user",
        "Start the units that were running again",
    ]
    positions = [names.index(name) for name in expected]
    assert positions == sorted(positions), names
    wait = tasks[names.index("Wait until nothing holds the token device")]
    assert wait["until"] == (
        "guildmaster_manager_draining.holders_complete "
        "and guildmaster_manager_draining.holders | length == 0"
    ), "an incomplete or non-empty scan must both block the replacement"


def test_manager_replacement_uses_a_bounded_command() -> None:
    """The replacement is bounded and a dry run reports it."""
    tasks = _tasks("guildmaster", "client_manager_refresh.yml")
    names = [str(task.get("name")) for task in tasks]
    probe = tasks[names.index("Read which configured user units are running")]
    probe_argv = [
        str(argument)
        for argument in typ.cast(
            "list[object]", _mapping(probe["ansible.builtin.command"])["argv"]
        )
    ]
    assert probe_argv[:2] == [
        "timeout",
        "{{ guildmaster_client_manager_timeout }}",
    ], "a stalled user bus must not hang the probe"
    assert (
        names.count("Require the replacement request to complete within its bound") == 1
    ), "a timed-out replacement is reported as a timeout"
    assert names.count("Require systemd to accept the replacement request") == 1, (
        "a client-side timeout and a refused request are reported separately"
    )
    drain = tasks[
        names.index("Require the drained units to stay out of their running state")
    ]
    drain_shell = _mapping(drain["ansible.builtin.shell"])
    assert drain_shell["executable"] == "/bin/bash", (
        "the CI runner's /bin/sh is dash, which has no pipefail"
    )
    assert "pipefail" in str(drain_shell["cmd"]), (
        "a failed drain command must not be masked by a later one"
    )
    replace = tasks[names.index("Replace the user manager that lacks the device group")]
    command = _mapping(replace["ansible.builtin.command"])
    argv = [str(argument) for argument in typ.cast("list[object]", command["argv"])]
    assert argv[:2] == [
        "timeout",
        "{{ guildmaster_client_manager_timeout }}",
    ], argv
    assert "{{ guildmaster_manager_next_action | default('restart') }}" in argv, argv
    assert replace["when"] == [
        "not ansible_check_mode",
        "guildmaster_manager_replace_needed | bool",
    ], replace
    assert replace["failed_when"] is False, "the bound, not the call, decides"
    report = tasks[names.index("Report the manager replacement in check mode")]
    assert report["changed_when"] is True, "a dry run reports the planned restart"
    report_argv = typ.cast(
        "list[object]", _mapping(report["ansible.builtin.command"])["argv"]
    )
    assert report_argv[0] == "/bin/echo", (
        "the planned action is published as observable evidence"
    )
    assert report["when"] == [
        "ansible_check_mode",
        "guildmaster_manager_replace_needed | bool",
    ], report


def test_owner_service_commands_run_as_the_owner() -> None:
    """User-unit commands run as the owner; the manager unit stays privileged."""
    tasks = _tasks("guildmaster", "client_manager_refresh.yml")
    names = [str(task.get("name")) for task in tasks]
    for name in (
        "Read which configured user units are running",
        "Stop the running user units, which drains their work",
        "Start the units that were running again",
        "Prove the replacement manager answers through systemctl --user",
    ):
        command = _mapping(tasks[names.index(name)]["ansible.builtin.command"])
        argv = [str(argument) for argument in typ.cast("list[object]", command["argv"])]
        assert "runuser" in argv, (name, argv)
        assert any(argument.startswith("XDG_RUNTIME_DIR=") for argument in argv), (
            name,
            argv,
        )
        assert not any(argument.startswith("--machine=") for argument in argv), (
            f"{name} must run as the owner, not address another manager: {argv}"
        )
    replace = tasks[names.index("Replace the user manager that lacks the device group")]
    replace_command = _mapping(replace["ansible.builtin.command"])
    replace_argv = [
        str(argument) for argument in typ.cast("list[object]", replace_command["argv"])
    ]
    assert "runuser" not in replace_argv, (
        "replacing user@UID.service is a privileged system action"
    )
    drain = _mapping(
        tasks[
            names.index("Require the drained units to stay out of their running state")
        ]["ansible.builtin.shell"]
    )
    assert "runuser" in str(drain["cmd"]), "the drain proof runs as the owner"
    assert "--machine=" not in str(drain["cmd"]), drain["cmd"]
    gate = _mapping(
        tasks[
            names.index(
                "Require every configured unit's state to be known before draining"
            )
        ]["ansible.builtin.assert"]
    )
    assert "guildmaster_manager_known_states" in str(gate["that"]), (
        "an unrecognised is-active answer is not a known stopped state"
    )


def test_manager_replacement_follows_the_recheck_and_one_deadline() -> None:
    """The action follows the recheck, and every wait shares one deadline."""
    tasks = _tasks("guildmaster", "client_manager_refresh.yml")
    names = [str(task.get("name")) for task in tasks]
    decision = next(
        task
        for task in tasks
        if task.get("name") == "Decide what the rechecked manager needs"
    )
    fact = _mapping(decision["ansible.builtin.set_fact"])
    assert "ansible_check_mode" in str(fact["guildmaster_manager_replace_needed"]), (
        "check mode always reports the proposed replacement"
    )
    assert "guildmaster_manager_recheck.stale" in str(
        fact["guildmaster_manager_replace_needed"]
    ), "a current manager is left alone"
    assert "linger_enabled" in str(fact["guildmaster_manager_replace_needed"]), (
        "an absent manager is only started when linger keeps it"
    )
    ready = tasks[
        names.index("Wait for the replacement manager to hold the device group")
    ]
    assert "manager_has_group" in str(ready["until"]), ready
    assert "guildmaster_previous_manager_pid | int" in str(ready["until"]), (
        "a restart that did not replace the process is not a recovery"
    )
    assert "guildmaster_manager_retries" in str(ready["retries"]), (
        "the retry count is derived from the time left"
    )
    ready_module = _mapping(ready["df12.buildlimits.user_manager_info"])
    assert ready_module["deadline_epoch"] == "{{ guildmaster_manager_deadline }}", (
        "the module rechecks the deadline before every attempt"
    )
    remaining = _mapping(
        tasks[names.index("Measure the time left for the credentials proof")][
            "ansible.builtin.set_fact"
        ]
    )
    assert "guildmaster_manager_deadline" in str(
        remaining["guildmaster_manager_remaining"]
    ), "every stage shares one readiness deadline"
    for guarded in (
        "Stop the running user units, which drains their work",
        "Require the drained units to stay out of their running state",
        "Wait until nothing holds the token device",
        "Wait for the replacement manager to hold the device group",
        "Prove the replacement manager answers through systemctl --user",
        "Start the units that were running again",
    ):
        task = tasks[names.index(guarded)]
        assert "not ansible_check_mode" in str(task.get("when")), (guarded, task)
    stop = tasks[names.index("Stop the running user units, which drains their work")]
    assert stop["changed_when"] is True, "only an actual stop is a change"
    running = "item.stdout in guildmaster_manager_running_states"
    assert stop["when"] == ["not ansible_check_mode", running], stop
    start = tasks[names.index("Start the units that were running again")]
    assert start["when"] == ["not ansible_check_mode", running], (
        "a unit that was not running is not started"
    )
    replace_task = next(
        task
        for task in tasks
        if task.get("name") == "Replace a user manager that lacks the device group"
    )
    states = _mapping(replace_task["vars"])["guildmaster_manager_running_states"]
    assert states == ["active", "activating", "reloading", "deactivating"], states


def test_manager_replacement_diagnostics_are_bounded_and_actionable() -> None:
    """A failed replacement reports the manager, its credentials and the fix."""
    text = (
        COLLECTION / "roles/guildmaster/tasks/client_manager_refresh.yml"
    ).read_text(encoding="utf-8")
    assert "rescue:" in text, "a failed replacement must not abandon the run silently"
    for fragment in (
        "Operator action",
        "Previous manager process",
        "Credential fields",
        "Manager journal",
    ):
        assert fragment in text, fragment
    for command in ("status", "journalctl"):
        assert command in text, command
    fail_block = text.split("Report the failed manager replacement")[-1]
    assert "\n        quiet:" not in fail_block, (
        "ansible.builtin.fail has no quiet argument"
    )


def test_recovery_units_are_only_the_replacements_clients() -> None:
    """One client's manager restart must not touch another account's services."""
    text = (
        COLLECTION / "roles/guildmaster/tasks/client_manager_refresh.yml"
    ).read_text(encoding="utf-8")
    assert "selectattr('user', 'equalto', guildmaster_client_manager.user)" in text, (
        "only the replaced manager's account units belong to this recovery"
    )
    assert "guildmaster_manager_drain_probe.results | reverse | list" in text, (
        "admission must become ready before its cache"
    )
