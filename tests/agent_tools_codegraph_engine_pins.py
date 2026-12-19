"""Reviewed task contract for the CodeGraph engine test boundary.

The overlay rewrites the role tasks the engine behaviour tests run. This
module names the tasks it may redirect, the includes it may follow, and the
host-path literals it refuses to leave in any unguarded task. A change here is
a deliberate review of the boundary, not a mechanical rename.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from test_yaml_task_utils import iter_yaml_tasks

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

ENGINE_TASK_FILE = "codegraph_engine.yml"
JOURNAL_ACCESS_TASK_FILE = "codegraph_journal_access.yml"
LIVENESS_TASK_FILE = "codegraph_liveness.yml"
# The telemetry sampler is observation only; it is reached after the
# exclusion guard, so its install tasks cannot run before validation.
TELEMETRY_TASK_FILE = "codegraph_telemetry.yml"
TELEMETRY_PACKAGE_TASK_FILE = "codegraph_telemetry_package.yml"
REVIEWED_INCLUDES = frozenset({
    JOURNAL_ACCESS_TASK_FILE,
    LIVENESS_TASK_FILE,
    TELEMETRY_TASK_FILE,
    TELEMETRY_PACKAGE_TASK_FILE,
})
# Deny by default: only these actions may reach Ansible. Everything else,
# prefixed or bare, becomes a fail-closed guard. The includes are validated by
# the reachable-target walk before this allowlist is consulted.
SAFE_ACTIONS = frozenset({
    "ansible.builtin.assert",
    "ansible.builtin.debug",
    "ansible.builtin.fail",
    "ansible.builtin.getent",
    "ansible.builtin.import_tasks",
    "ansible.builtin.include_tasks",
    "ansible.builtin.meta",
    "ansible.builtin.set_fact",
    "assert",
    "debug",
    "fail",
    "getent",
    "import_tasks",
    "include_tasks",
    "meta",
    "set_fact",
})
# Task-level keywords, so an action key can be recognised whatever its module
# name or FQCN. An unknown key is treated as an action, which fails closed.
TASK_KEYWORDS = frozenset({
    "any_errors_fatal",
    "args",
    "always",
    "become",
    "become_flags",
    "become_method",
    "become_user",
    "block",
    "changed_when",
    "check_mode",
    "collections",
    "delegate_facts",
    "delegate_to",
    "delay",
    "environment",
    "failed_when",
    "ignore_errors",
    "ignore_unreachable",
    "listen",
    "loop",
    "loop_control",
    "module_defaults",
    "name",
    "no_log",
    "notify",
    "register",
    "rescue",
    "retries",
    "run_once",
    "tags",
    "throttle",
    "timeout",
    "until",
    "vars",
    "when",
})
# Every literal that would let an unguarded task reach outside the fixture.
HOST_PATH_LITERALS = (
    "/etc/",
    "/opt/",
    "/var/lib/",
    "/usr/local/",
    "/run/",
    "/home/",
    "/tmp/",  # ruff: ignore[hardcoded-temp-file] - a scan literal, not a file operation
)
GUARD_MARKER = "[codegraph-engine-fixture] "
ENGINE_UNIT_NAME = "codegraph-engine.service"
LIVENESS_TIMER_NAME = "codegraph-engine-liveness.timer"
ENGINE_UNIT_PATH = "/etc/systemd/system/{{ agent_tools_codegraph_engine_unit }}"
LIVENESS_TIMER_PATH = "/etc/systemd/system/{{ agent_tools_codegraph_liveness_timer }}"
SUDOERS_PATH = "/etc/sudoers.d/sysdoctor-codegraph"
TELEMETRY_TIMER_PATH = "/etc/systemd/system/{{ agent_tools_codegraph_telemetry_timer }}"
MEMINFO_PATH = "/proc/meminfo"
CGROUP_MEMORY_PATH = "/sys/fs/cgroup/memory.max"
_HANDOFF_WHEN = [
    "not (agent_tools_manage_codegraph_daemon | bool)",
    "agent_tools_codegraph_engine_unit_file.stat.exists",
    "not ansible_check_mode",
]
# The role's folded scalar keeps this line break: the continuation is more
# indented than the first line, which YAML does not fold.
_TIMER_CONDITION = (
    "not (agent_tools_manage_codegraph_daemon | bool\n"
    "     and agent_tools_codegraph_liveness_enabled | bool)"
)
# The telemetry sampler is observation only, so its hand-off just looks for the
# timer unit; the fixture never installs one, which keeps the service manager
# untouched in the released-engine runs.
# The role's folded scalar keeps this line break: the continuation is more
# indented than the first line, which YAML does not fold.
_TELEMETRY_CONDITION = (
    "not (agent_tools_manage_codegraph_daemon | bool\n"
    "     and agent_tools_codegraph_telemetry_enabled | bool)"
)
_TIMER_WHEN = [
    _TIMER_CONDITION,
    "agent_tools_codegraph_liveness_timer_file.stat.exists",
    "not ansible_check_mode",
]
_HANDOFF_ARGUMENTS: dict[str, object] = {
    "name": "{{ agent_tools_codegraph_engine_unit }}",
    "enabled": False,
    "state": "stopped",
    "daemon_reload": True,
}
_TIMER_HANDOFF_ARGUMENTS: dict[str, object] = {
    "name": "{{ agent_tools_codegraph_liveness_timer }}",
    "enabled": False,
    "state": "stopped",
}


class EngineFixtureError(RuntimeError):
    """Raised when the role no longer matches the reviewed fixture boundary."""


@dataclasses.dataclass(frozen=True, slots=True)
class PinnedTask:
    """One reviewed task whose action and conditions the overlay pins.

    Parameters
    ----------
    task_file : str
        Task file below the role's ``tasks/`` directory.
    name : str
        Task name the overlay locates and pins.
    action : str
        Fully qualified action the task must use.
    arguments : dict[str, object]
        Exact action arguments the task must declare.
    when : object
        Exact ``when`` value the task must declare.
    register : str | None
        Exact ``register`` value, or ``None`` when the task registers nothing.
    redirect : tuple[str, str] | None, default=None
        Argument key and fixture attribute for the redirected value. For
        ``argv``, only the executable element is replaced.
    extra : dict[str, object], default_factory=dict
        Further reviewed task keys and their exact values.
    """

    task_file: str
    name: str
    action: str
    arguments: dict[str, object]
    when: object
    register: str | None
    redirect: tuple[str, str] | None = None
    extra: dict[str, object] = dataclasses.field(default_factory=dict)


PINNED_TASKS = (
    PinnedTask(
        task_file=ENGINE_TASK_FILE,
        name="Check the CodeGraph engine system unit file",
        action="ansible.builtin.stat",
        arguments={"path": ENGINE_UNIT_PATH},
        when="not (agent_tools_manage_codegraph_daemon | bool)",
        register="agent_tools_codegraph_engine_unit_file",
        redirect=("path", "engine_unit"),
    ),
    PinnedTask(
        task_file=ENGINE_TASK_FILE,
        name="Stop and disable the CodeGraph engine service",
        action="ansible.builtin.systemd",
        arguments=_HANDOFF_ARGUMENTS,
        when=_HANDOFF_WHEN,
        register="agent_tools_codegraph_engine_disable",
    ),
    PinnedTask(
        task_file=JOURNAL_ACCESS_TASK_FILE,
        name="Remove the CodeGraph journal read permission on hand-off",
        action="ansible.builtin.file",
        arguments={"path": SUDOERS_PATH, "state": "absent"},
        when="not (agent_tools_manage_codegraph_daemon | bool)",
        register=None,
        redirect=("path", "sudoers"),
    ),
    PinnedTask(
        task_file=TELEMETRY_TASK_FILE,
        name="Check the CodeGraph telemetry sampler timer unit file",
        action="ansible.builtin.stat",
        arguments={"path": TELEMETRY_TIMER_PATH},
        when=_TELEMETRY_CONDITION,
        register="agent_tools_codegraph_telemetry_timer_file",
        redirect=("path", "telemetry_timer"),
    ),
    PinnedTask(
        task_file=LIVENESS_TASK_FILE,
        name="Check the CodeGraph liveness timer unit file",
        action="ansible.builtin.stat",
        arguments={"path": LIVENESS_TIMER_PATH},
        when=_TIMER_CONDITION,
        register="agent_tools_codegraph_liveness_timer_file",
        redirect=("path", "liveness_timer"),
    ),
    PinnedTask(
        task_file=LIVENESS_TASK_FILE,
        name="Stop and disable the CodeGraph liveness timer",
        action="ansible.builtin.systemd",
        arguments=_TIMER_HANDOFF_ARGUMENTS,
        when=_TIMER_WHEN,
        register=None,
    ),
    PinnedTask(
        task_file=ENGINE_TASK_FILE,
        name="Read the host's exact memory total",
        action="ansible.builtin.slurp",
        arguments={"src": MEMINFO_PATH},
        when="agent_tools_manage_codegraph_daemon | bool",
        register="agent_tools_codegraph_host_meminfo",
        redirect=("src", "meminfo"),
        extra={"failed_when": False},
    ),
    PinnedTask(
        task_file=ENGINE_TASK_FILE,
        name="Read the host's page size",
        action="ansible.builtin.command",
        arguments={"argv": ["getconf", "PAGESIZE"]},
        when=None,
        register="agent_tools_codegraph_host_pagesize",
        redirect=("argv", "getconf"),
        extra={"changed_when": False, "failed_when": False, "check_mode": False},
    ),
    PinnedTask(
        task_file=ENGINE_TASK_FILE,
        name="Read the root cgroup's memory limit",
        action="ansible.builtin.slurp",
        arguments={"src": CGROUP_MEMORY_PATH},
        when=None,
        register="agent_tools_codegraph_root_memory_max",
        redirect=("src", "cgroup_memory"),
        extra={"failed_when": False},
    ),
)


def _find_task(
    tasks: list[dict[str, object]],
    name: str,
    task_file: str,
) -> dict[str, object]:
    """Return the named task, refusing a missing or duplicated name.

    Returns
    -------
    dict[str, object]
        The single task mapping with the requested name.

    Raises
    ------
    EngineFixtureError
        If the name matches anything other than exactly one task.
    """
    matches = [task for task in iter_yaml_tasks(tasks) if task.get("name") == name]
    if len(matches) != 1:
        message = (
            f"expected exactly one {name!r} task in {task_file}; got {len(matches)}"
        )
        raise EngineFixtureError(message)
    return matches[0]


def _verify_pins(documents: dict[str, list[dict[str, object]]]) -> None:
    """Refuse any difference from the reviewed task contract."""
    for pin in PINNED_TASKS:
        _verify_pin(pin, _find_task(documents[pin.task_file], pin.name, pin.task_file))


def _verify_pin(pin: PinnedTask, task: dict[str, object]) -> None:
    """Refuse one pinned task whose review fields have drifted.

    Raises
    ------
    EngineFixtureError
        If the task's keys or any review field differ from the pin.
    """
    allowed = {"name", pin.action, "register", "when", *pin.extra}
    unexpected = set(task) - allowed
    if unexpected:
        message = f"{pin.name!r} has unreviewed keys {sorted(unexpected)}"
        raise EngineFixtureError(message)
    _require_matches(pin, "arguments", task.get(pin.action), pin.arguments)
    _require_matches(pin, "when", task.get("when"), pin.when)
    _require_matches(pin, "register", task.get("register"), pin.register)
    for key, value in pin.extra.items():
        _require_matches(pin, key, task.get(key), value)


def _require_matches(
    pin: PinnedTask,
    field: str,
    actual: object,
    expected: object,
) -> None:
    """Refuse one pin field that differs from its reviewed value.

    Raises
    ------
    EngineFixtureError
        If *actual* differs from *expected*.
    """
    if actual != expected:
        message = f"{pin.name!r} {field} drifted: {actual!r}"
        raise EngineFixtureError(message)


def _redirect_pinned_paths(
    documents: dict[str, list[dict[str, object]]],
    redirects: cabc.Mapping[str, str],
) -> None:
    """Point each redirectable pinned task at its fixture path."""
    for pin in PINNED_TASKS:
        _redirect_pin(pin, documents, redirects)


def _redirect_pin(
    pin: PinnedTask,
    documents: dict[str, list[dict[str, object]]],
    redirects: cabc.Mapping[str, str],
) -> None:
    """Redirect one pinned task when the contract names a redirect.

    Raises
    ------
    EngineFixtureError
        If a required redirect is missing from *redirects*.
    """
    if pin.redirect is None:
        return
    key, attribute = pin.redirect
    if attribute not in redirects:
        message = f"missing fixture redirect {attribute!r} for {pin.name!r}"
        raise EngineFixtureError(message)
    task = _find_task(documents[pin.task_file], pin.name, pin.task_file)
    arguments = typ.cast("dict[str, object]", task[pin.action])
    if key == "argv":
        argv = typ.cast("list[object]", arguments["argv"])
        argv[0] = redirects[attribute]
    else:
        arguments[key] = redirects[attribute]


def _refuse_handler_files(roles_path: Path) -> None:
    """Refuse a role whose handlers have not been through the task checks.

    Raises
    ------
    EngineFixtureError
        If the copied role ships any handler YAML file.
    """
    handlers_directory = roles_path / "handlers"
    if not handlers_directory.is_dir():
        return
    handler_entries = sorted(handlers_directory.iterdir())
    if handler_entries:
        message = (
            "handler files are not modelled by the CodeGraph engine fixture: "
            f"{[path.name for path in handler_entries]}"
        )
        raise EngineFixtureError(message)
