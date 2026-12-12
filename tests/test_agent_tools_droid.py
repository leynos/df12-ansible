"""Regression tests for Factory Droid and Lody configuration contracts in agent_tools.

Checks that Factory Droid DeepSeek custom models are configured through
the factory_droid_model module with the role's API key argument and no_log, that
Lody authentication tokens are passed via argv, and that user-systemd
operations receive the managed user's bus environment. It also verifies that
the droid-daemon service exposes ~/.local/bin in PATH so bare console-script
hook commands resolve correctly.
"""

import re
import typing as typ
from pathlib import Path

from ansible_test_utils import extract_task
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
    task_module_str,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
AGENT_TOOLS_LODY_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/lody_daemon.yml"
)
AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
SYSTEMD_USER_ENVIRONMENT = "{{ agent_tools_systemd_user_environment }}"


def _uses_systemd_user_manager(task: YamlTask) -> bool:
    """Return whether a task invokes the managed user's systemd manager."""
    systemd_args = task.get("ansible.builtin.systemd")
    if isinstance(systemd_args, dict) and systemd_args.get("scope") == "user":
        return True

    command_args = task.get("ansible.builtin.command")
    if not isinstance(command_args, dict):
        return False
    argv = command_args.get("argv")
    return isinstance(argv, list) and argv[:2] == ["systemctl", "--user"]


def test_user_systemd_operations_receive_managed_user_bus_environment() -> None:
    """Verify every user-systemd operation can reach the managed user's bus."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    expected_runtime_dir = "/run/user/{{ ansible_facts['user_uid'] }}"
    assert defaults["agent_tools_systemd_user_runtime_dir"] == expected_runtime_dir, (
        "the runtime directory must follow the gathered managed-user UID"
    )
    assert defaults["agent_tools_systemd_user_environment"] == {
        "XDG_RUNTIME_DIR": "{{ agent_tools_systemd_user_runtime_dir }}",
        "DBUS_SESSION_BUS_ADDRESS": (
            "unix:path={{ agent_tools_systemd_user_runtime_dir }}/bus"
        ),
    }, "the shared environment must identify the managed user's systemd bus"

    tasks = [
        task
        for task_file in (AGENT_TOOLS_TASKS, AGENT_TOOLS_LODY_TASKS)
        for task in iter_yaml_tasks(load_yaml_tasks(task_file))
        if _uses_systemd_user_manager(task)
    ]
    assert tasks, "expected agent_tools to manage at least one systemd user service"
    missing_environment = [
        task.get("name")
        for task in tasks
        if task.get("environment") != SYSTEMD_USER_ENVIRONMENT
    ]
    assert not missing_environment, (
        "user-systemd tasks must supply the managed user's runtime and bus "
        f"environment; missing from {missing_environment!r}"
    )


def test_droid_gets_deepseek_custom_models_without_logging_token() -> None:
    """Verify Droid DeepSeek models use the key argument without logging."""
    content = AGENT_TOOLS_TASKS.read_text()
    task = extract_task(content, "Configure Factory Droid DeepSeek custom models")
    expected_fragments = (
        "df12.agent_configs.factory_droid_model",
        "https://api.deepseek.com/anthropic",
        "deepseek-v4-pro[1m]",
        "- model: deepseek-v4-pro",
        'api_key: "{{ agent_tools_deepseek_api_key }}"',
        "no_log: true",
        "deepseek-v4-pro",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_fragments if fragment not in task
    )
    assert not missing_fragments, (
        f"DeepSeek custom-model task is missing fragments: {missing_fragments!r}"
    )


def test_lody_login_uses_argv_for_auth_token() -> None:
    """Verify Lody login passes the auth token without shell-style splitting."""
    tasks = load_yaml_tasks(AGENT_TOOLS_LODY_TASKS)
    task = find_yaml_task(tasks, "Login to Lody before starting service")
    command_args = task_module(task, "ansible.builtin.command")

    assert "cmd" not in command_args, (
        "Lody login must not interpolate the auth token into a command string"
    )
    assert command_args["argv"] == [
        "{{ ansible_env.HOME }}/.bun/bin/lody",
        "login",
        "--auth",
        "{{ agent_tools_lody_auth_token }}",
    ], "Lody login must pass executable and auth token as separate argv entries"


def test_lody_unit_install_registers_service_file_change() -> None:
    """Verify Lody unit changes are available to service restart guards."""
    tasks = load_yaml_tasks(AGENT_TOOLS_LODY_TASKS)
    task = find_yaml_task(tasks, "Install Lody daemon systemd user service")

    assert task["register"] == "agent_tools_lody_daemon_unit", (
        "expected task register to expose agent_tools_lody_daemon_unit"
    )


def test_agent_tools_main_imports_lody_service_tasks() -> None:
    """Keep the focused Lody task entry point wired into the role."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Manage Lody daemon service tasks")
    import_args = task.get("ansible.builtin.import_tasks")

    assert import_args == "lody_daemon.yml", (
        "agent_tools main tasks must import the isolated Lody service tasks"
    )


def test_droid_daemon_service_exposes_local_bin_in_path() -> None:
    """Verify the droid-daemon systemd unit sets PATH so hook commands resolve."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Install droid daemon systemd user service")
    content = task_module_str(task, "ansible.builtin.copy", "content")
    assert "Environment=PATH=" in content, (
        "droid-daemon.service must declare Environment=PATH= so bare hook "
        "commands resolve under the systemd session"
    )
    assert "/.local/bin" in content, (
        "droid-daemon.service PATH must include ~/.local/bin for uv console scripts"
    )


def _assert_bun_package_change_fact(tasks: list[YamlTask]) -> None:
    """Assert the set_fact expression inspects the Bun global-install loop result."""
    change_task = find_yaml_task(tasks, "Capture Lody Bun package change")
    set_fact_args = task_module(change_task, "ansible.builtin.set_fact")
    expr = typ.cast("str", set_fact_args["agent_tools_lody_bun_package_changed"])
    assert all(
        fragment in expr
        for fragment in (
            "agent_tools_lody_package_results",
            "equalto', 'lody'",
            "rejectattr('skipped', 'defined')",
            "selectattr('changed')",
        )
    ), "Required fragments must be present"


def _assert_runtime_state_probe(tasks: list[YamlTask]) -> None:
    """Assert the runtime-state probe command targets the Lody systemd user service."""
    status_task = find_yaml_task(tasks, "Check Lody daemon runtime state")
    status_command = task_module(status_task, "ansible.builtin.command")
    assert status_command["argv"] == [
        "systemctl",
        "--user",
        "is-active",
        "lody-daemon.service",
    ], "expected status_task to probe the Lody systemd user service"
    assert status_task["changed_when"] is False, (
        "expected status_task changed_when to remain false"
    )
    assert status_task["failed_when"] is False, (
        "expected status_task failed_when to remain false"
    )
    assert "not ansible_check_mode" not in typ.cast(
        "list[str]", status_task.get("when", [])
    ), "expected status_task when clauses not to skip runtime probing in check mode"


def _assert_login_guard(tasks: list[YamlTask]) -> None:
    """Assert the login task is guarded by check mode and a change-or-stopped predicate."""
    login_task = find_yaml_task(tasks, "Login to Lody before starting service")
    assert login_task.get("changed_when") is True, (
        "expected login task to report changed so the authentication "
        "side-effect is visible"
    )
    login_when = typ.cast(
        "list[str]",
        login_task["when"],
    )
    assert login_when[0] == "not ansible_check_mode", (
        "expected login_when to guard check mode before runtime-state references"
    )
    assert "agent_tools_lody_auth_token_available" in login_when, (
        "expected login_when to reuse the shared Lody auth-token availability predicate"
    )
    assert (
        "agent_tools_lody_bun_package_changed | default(false) or "
        "agent_tools_lody_daemon_unit.changed or "
        "agent_tools_lody_daemon_runtime_state.rc != 0" in login_when
    ), "expected login_when to require package, unit, or stopped-service work"


def _assert_restart_guard(tasks: list[YamlTask]) -> None:
    """Assert the restart task requires an active daemon and a change trigger."""
    restart_task = find_yaml_task(tasks, "Restart changed Lody daemon service")
    restart_args = task_module(restart_task, "ansible.builtin.systemd")
    assert restart_args["state"] == "restarted", (
        "expected restart_args state to restart the service"
    )
    restart_when = typ.cast("list[str]", restart_task["when"])
    assert restart_when[0] == "not ansible_check_mode", (
        "expected restart_when to guard check mode before runtime-state references"
    )
    assert "agent_tools_lody_daemon_runtime_state.rc == 0" in restart_when, (
        "expected restart_when to require an already-running Lody daemon"
    )
    assert (
        "agent_tools_lody_bun_package_changed | default(false) or "
        "agent_tools_lody_daemon_unit.changed" in restart_when
    ), "expected restart_when to require a Lody package or unit change"


def _assert_start_guard(tasks: list[YamlTask]) -> None:
    """Assert the start task fires only when the daemon is not already active."""
    start_task = find_yaml_task(tasks, "Start stopped Lody daemon service")
    start_args = task_module(start_task, "ansible.builtin.systemd")
    assert start_args["state"] == "started", (
        "expected start_args state to start the service"
    )
    start_when = typ.cast("list[str]", start_task["when"])
    assert start_when[0] == "not ansible_check_mode", (
        "expected start_when to guard check mode before runtime-state references"
    )
    assert "agent_tools_lody_daemon_runtime_state.rc != 0" in start_when, (
        "expected start_when to require a stopped Lody daemon"
    )


def test_lody_service_restart_is_limited_to_change_triggers() -> None:
    """Verify Lody restarts only when changed and already running."""
    tasks = load_yaml_tasks(AGENT_TOOLS_LODY_TASKS)
    _assert_bun_package_change_fact(tasks)
    _assert_runtime_state_probe(tasks)
    _assert_login_guard(tasks)
    _assert_restart_guard(tasks)
    _assert_start_guard(tasks)


def test_lody_disable_only_stops_when_explicitly_disabled() -> None:
    """Verify missing auth tokens do not stop an already-running Lody daemon."""
    tasks = load_yaml_tasks(AGENT_TOOLS_LODY_TASKS)
    manage_task = find_yaml_task(tasks, "Manage Lody daemon user service")
    service_file_task = find_yaml_task(tasks, "Check Lody daemon service file")
    disable_task = find_yaml_task(tasks, "Disable Lody daemon service")

    assert manage_task["when"] == [
        "agent_tools_enable_lody | bool",
        "agent_tools_lody_auth_token_available",
    ], "the enabled Lody branch must reuse the shared token-availability predicate"
    assert service_file_task["when"] == "not (agent_tools_enable_lody | bool)", (
        "the service-file probe should only run when Lody is explicitly disabled"
    )
    assert disable_task["when"] == [
        "not (agent_tools_enable_lody | bool)",
        "agent_tools_lody_daemon_service.stat.exists",
        "not ansible_check_mode",
    ], "missing auth tokens must not stop an existing Lody daemon"


def test_lody_service_decision_reports_token_safe_diagnostics() -> None:
    """Verify the Lody service branch emits useful token-safe diagnostics."""
    tasks = load_yaml_tasks(AGENT_TOOLS_LODY_TASKS)
    fact_task = find_yaml_task(tasks, "Capture Lody auth token availability")
    task = find_yaml_task(tasks, "Report Lody daemon service decision")
    set_fact_args = task_module(fact_task, "ansible.builtin.set_fact")
    token_predicate = typ.cast(
        "str", set_fact_args["agent_tools_lody_auth_token_available"]
    )
    debug_args = task_module(task, "ansible.builtin.debug")
    msg = typ.cast("str", debug_args["msg"])

    assert fact_task["changed_when"] is False, (
        "Capture Lody auth token availability must set changed_when: false, got "
        f"{fact_task['changed_when']!r}"
    )
    assert all(
        fragment in token_predicate
        for fragment in (
            "agent_tools_lody_auth_token | default('', true)",
            "length) > 0",
        )
    ), "Required fragments must be present"
    assert debug_args["verbosity"] == 1, (
        "Lody service diagnostics should be visible under -v without adding "
        "noise to default playbook runs"
    )
    assert all(
        fragment in msg
        for fragment in (
            "host={{ inventory_hostname }}",
            "service=lody-daemon.service",
            "enabled={{ agent_tools_enable_lody | bool }}",
            "token_available={{ agent_tools_lody_auth_token_available | string | lower }}",
            "stop disabled service",
            "manage enabled service",
            "skip enabled service without token",
        )
    ), "Required fragments must be present"
    assert re.search(r"agent_tools_lody_auth_token\b", msg) is None, (
        "diagnostics must not interpolate token values"
    )


def _assert_service_routes_output_to_journal(
    tasks: list[YamlTask], task_name: str, service_name: str
) -> None:
    """Assert the named install task includes journal routing directives."""
    task = find_yaml_task(tasks, task_name)
    content = task_module_str(task, "ansible.builtin.copy", "content")
    assert all(
        fragment in content
        for fragment in (
            "StandardOutput=journal",
            "StandardError=journal",
            "Environment=PATH=",
            "/.local/bin",
        )
    ), "Required fragments must be present"


def test_droid_daemon_service_routes_output_to_journal() -> None:
    """Verify the droid-daemon unit routes stdout/stderr to the journal."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    _assert_service_routes_output_to_journal(
        tasks,
        "Install droid daemon systemd user service",
        "droid-daemon.service",
    )


def test_lody_daemon_service_routes_output_to_journal() -> None:
    """Verify the lody-daemon unit routes stdout/stderr to the journal."""
    tasks = load_yaml_tasks(AGENT_TOOLS_LODY_TASKS)
    _assert_service_routes_output_to_journal(
        tasks,
        "Install Lody daemon systemd user service",
        "lody-daemon.service",
    )
