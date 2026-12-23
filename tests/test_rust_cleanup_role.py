"""Rendered contract tests for the rust_cleanup role's systemd units.

Each unit is checked fragment by fragment and then pinned whole by the Syrupy
snapshot at the end of the module. The snapshot normalizes the two values that
stand for a host: the entry point and the configuration path, which are
placeholders there so the pinned text carries no home directory.

:mod:`rust_cleanup_role_support` renders the templates, so this module states
only what the units must contain. The companion
:mod:`test_rust_cleanup_role_config` covers the scan-root configuration.
"""

from rust_cleanup_role_support import (
    CONFIG_PATH,
    ENTRYPOINT,
    ROLE,
    render_template,
    service,
)
from syrupy.assertion import SnapshotAssertion
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

ROLE_TASKS = ROLE / "tasks/main.yml"

_TIMER_TASK_NAMES = (
    "Install rust-cleanup systemd user service",
    "Install rust-cleanup systemd user timer",
    "Reload user systemd for rust-cleanup units",
    "Enable rust-cleanup timer",
    "Check rust-cleanup timer runtime state",
    "Restart changed rust-cleanup timer",
    "Start stopped rust-cleanup timer",
)
_SYSTEMD_USER_ENVIRONMENT = {
    "XDG_RUNTIME_DIR": "/run/user/{{ rust_cleanup_user_id.stdout }}",
}
_TIMER_PROBE_ARGV = [
    "systemctl",
    "--user",
    "is-active",
    "rust-cleanup.timer",
]
_TIMER_PROBE_FAILURE_CONDITION = "rust_cleanup_timer_runtime_state.rc not in [0, 3, 4]"
_TIMER_RESTART_CONDITIONS = [
    "not ansible_check_mode",
    "rust_cleanup_timer_runtime_state.rc == 0",
    "rust_cleanup_service.changed or rust_cleanup_timer.changed",
]
_TIMER_START_CONDITIONS = [
    "not ansible_check_mode",
    "rust_cleanup_timer_runtime_state.rc in [3, 4]",
]

# Stand in for host-shaped paths where rendered text is pinned rather than
# asserted on. A fixture home directory is meaningless outside the test module,
# and pinning one would put a host-shaped path into a tracked snapshot.
_SNAPSHOT_ENTRYPOINT = "<entrypoint>"
_SNAPSHOT_CONFIG_PATH = "<config>"


def _tasks() -> list[YamlTask]:
    """Load the rust-cleanup role's main task list."""
    return load_yaml_tasks(ROLE_TASKS)


def test_timer_defaults_to_a_five_minute_sweep() -> None:
    """The role's shipped default is what the timer unit renders as its cadence."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    assert defaults["rust_cleanup_timer_interval"] == "5min", "default cadence drifted"

    interval = str(defaults["rust_cleanup_timer_interval"])
    timer = render_template(
        "rust-cleanup.timer.j2",
        rust_cleanup_entrypoint=ENTRYPOINT,
        rust_cleanup_timer_interval=interval,
    )

    assert f"OnActiveSec={interval}" in timer, "activation schedule drifted"
    assert f"OnUnitActiveSec={interval}" in timer, "recurring schedule drifted"
    assert "OnBootSec=" not in timer, "boot-relative scheduling must be removed"
    assert "Persistent=" not in timer, "persistent calendar catch-up must be removed"


def test_rust_cleanup_timer_restart_is_limited_to_unit_changes() -> None:
    """Protect the timer probe and the restart-versus-start decision split.

    An active timer is restarted only when the service or timer template
    changes. An inactive or absent timer is started, while unexpected probe
    errors fail the role instead of being treated as a stopped timer.
    """
    tasks = _tasks()
    probe = find_yaml_task(tasks, "Check rust-cleanup timer runtime state")
    restart = find_yaml_task(tasks, "Restart changed rust-cleanup timer")
    start = find_yaml_task(tasks, "Start stopped rust-cleanup timer")
    expected_names = [
        task.get("name") for task in tasks if isinstance(task.get("name"), str)
    ]

    assert [expected_names.index(name) for name in _TIMER_TASK_NAMES] == sorted(
        expected_names.index(name) for name in _TIMER_TASK_NAMES
    ), "unit installation, reload, enablement, probe, restart and start order drifted"

    probe_args = task_module(probe, "ansible.builtin.command")
    assert probe_args == {"argv": _TIMER_PROBE_ARGV}, (
        "the runtime probe must inspect only the rust-cleanup timer"
    )
    assert probe["changed_when"] is False, "the runtime probe must be observational"
    assert probe["failed_when"] == _TIMER_PROBE_FAILURE_CONDITION, (
        "only active, inactive and unknown-unit statuses are valid probe results"
    )
    assert probe["register"] == "rust_cleanup_timer_runtime_state", (
        "the timer probe result must feed the lifecycle decisions"
    )
    assert probe["environment"] == _SYSTEMD_USER_ENVIRONMENT, (
        "the probe must address the managed user's systemd manager"
    )

    restart_args = task_module(restart, "ansible.builtin.systemd_service")
    assert restart_args == {
        "name": "rust-cleanup.timer",
        "scope": "user",
        "state": "restarted",
    }, "an active timer must be rearmed after either managed unit changes"
    assert restart["when"] == _TIMER_RESTART_CONDITIONS, (
        "the timer must restart only when active and a unit changed"
    )
    assert restart["register"] == "rust_cleanup_timer_restart", (
        "the timer restart outcome must be registered"
    )
    assert restart["environment"] == _SYSTEMD_USER_ENVIRONMENT, (
        "the restart must address the managed user's systemd manager"
    )

    start_args = task_module(start, "ansible.builtin.systemd_service")
    assert start_args == {
        "name": "rust-cleanup.timer",
        "scope": "user",
        "state": "started",
    }, "a stopped or absent timer must be started"
    assert start["when"] == _TIMER_START_CONDITIONS, (
        "the start task must handle only inactive or absent timers"
    )
    assert start["register"] == "rust_cleanup_timer_start", (
        "the timer start outcome must be registered"
    )
    assert start["environment"] == _SYSTEMD_USER_ENVIRONMENT, (
        "the start must address the managed user's systemd manager"
    )


def test_rust_cleanup_timer_is_enabled_and_reloaded_safely() -> None:
    """Protect unit reload and timer enablement ordering and check-mode guards.

    Provisioning reloads the user manager after either rendered unit changes,
    then enables the timer without forcing a start before the runtime probe.
    Neither operation mutates systemd during check mode.
    """
    tasks = _tasks()
    reload_task = find_yaml_task(tasks, "Reload user systemd for rust-cleanup units")
    enable_task = find_yaml_task(tasks, "Enable rust-cleanup timer")
    service_template = find_yaml_task(
        tasks, "Install rust-cleanup systemd user service"
    )
    timer_template = find_yaml_task(tasks, "Install rust-cleanup systemd user timer")

    assert (
        tasks.index(service_template)
        < tasks.index(timer_template)
        < tasks.index(reload_task)
        < tasks.index(enable_task)
    ), "systemd must load both units before enabling the timer"

    reload_args = task_module(reload_task, "ansible.builtin.systemd_service")
    assert reload_args == {"daemon_reload": True, "scope": "user"}, (
        "the user manager must reload after managed unit files change"
    )
    assert reload_task["when"] == [
        "not ansible_check_mode",
        "rust_cleanup_service.changed or rust_cleanup_timer.changed",
    ], "reload must remain limited to changed units and disabled in check mode"
    assert reload_task["environment"] == _SYSTEMD_USER_ENVIRONMENT, (
        "the reload must address the managed user's systemd manager"
    )

    enable_args = task_module(enable_task, "ansible.builtin.systemd_service")
    assert enable_args == {
        "name": "rust-cleanup.timer",
        "scope": "user",
        "enabled": True,
    }, "enablement must not also force the timer state"
    assert enable_task["when"] == ["not ansible_check_mode"], (
        "timer enablement must be disabled in check mode"
    )
    assert enable_task["environment"] == _SYSTEMD_USER_ENVIRONMENT, (
        "enablement must address the managed user's systemd manager"
    )


def test_service_performs_one_configured_cleanup_invocation() -> None:
    """The service runs one root-free sweep and retains low priority.

    The sweep resolves its own roots, so passing one here would override both
    the configuration file and the built-in defaults. Nothing may guard the
    invocation either: a root that is missing at run time is reported and
    skipped by the sweep, and a guard would turn that report into a silent
    no-op.
    """
    rendered = service(manage_roots=False)
    expected_fragments = (
        f'rust-cleanup "{ENTRYPOINT}"',
        "Nice=10",
        "IOSchedulingClass=idle",
    )
    missing = {fragment for fragment in expected_fragments if fragment not in rendered}
    assert not missing, (
        f"service must use one low-priority root-free invocation: {sorted(missing)}"
    )
    assert "%h/.lody/repos" not in rendered, "service must not hard-code a scan root"
    assert "|| exit 0" not in rendered, "service must not guard on a single root"
    assert "--config" not in rendered, "an unmanaged service must not pass --config"
    assert "xargs" not in rendered, "service must not split the global sweep"


def test_managed_roots_are_passed_through_one_config_flag() -> None:
    """Opting in adds exactly one ``--config`` and still no positional root.

    The whole ``ExecStart`` line is compared, not fragments: a template that
    grew a positional root would keep one ``ENTRYPOINT`` and one ``--config``
    and still pass a fragment check, which is exactly the failure this test
    exists to catch.
    """
    rendered = service(manage_roots=True)

    commands = [line for line in rendered.splitlines() if line.startswith("ExecStart=")]
    expected = (
        "ExecStart=/bin/sh -lc 'exec \"$$@\"' rust-cleanup "
        f'"{ENTRYPOINT}" --config "{CONFIG_PATH}"'
    )
    assert commands == [expected], (
        f"the managed service command is not exactly one configured sweep: {commands}"
    )
    assert "--config" not in service(manage_roots=False), (
        "the default renders a --config the role does not manage"
    )


def test_units_render_the_reviewed_systemd_contract(
    snapshot: SnapshotAssertion,
) -> None:
    """Pin both rendered units whole, not only the fragments named above.

    A fragment assertion cannot see a directive that stops being written, moves
    to another section, or changes value in a way no test names. Rendering is
    deterministic once the host-shaped paths are placeholders, so the units are
    pinned verbatim and need no further normalization.

    Parameters
    ----------
    snapshot : SnapshotAssertion
        Syrupy fixture holding the reviewed unit text.
    """
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")
    interval = str(defaults["rust_cleanup_timer_interval"])
    rendered = {
        "rust-cleanup.service.j2": render_template(
            "rust-cleanup.service.j2",
            rust_cleanup_entrypoint=_SNAPSHOT_ENTRYPOINT,
            rust_cleanup_config_path=_SNAPSHOT_CONFIG_PATH,
            rust_cleanup_manage_scan_roots=False,
            rust_cleanup_lease_cargo=False,
        ),
        "rust-cleanup.timer.j2": render_template(
            "rust-cleanup.timer.j2",
            rust_cleanup_entrypoint=_SNAPSHOT_ENTRYPOINT,
            rust_cleanup_timer_interval=interval,
        ),
    }

    assert rendered == snapshot, "the rendered systemd units changed"
