"""Regression tests for the CodeGraph engine's system-unit contract.

The resident CodeGraph engine runs as the dedicated ``codegraph`` user from a
system unit, so its inotify watches are charged to that UID rather than to the
owner. The suite pins the lifecycle the root entry point ``codegraph_engine.yml``
applies to that unit, the retirement of the user unit ADR 008 introduced, and
the read-only check for owner processes that still run an engine. It reads the
role's task files and defaults rather than provisioning a host, so it catches
contract drift without systemd or a running engine. Run it with::

    uv run pytest tests/test_agent_tools_codegraph_engine.py
"""

import re
import typing as typ
from pathlib import Path

from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
AGENT_TOOLS_TASKS = ROLE_DIR / "tasks/main.yml"
ENGINE_TASKS = ROLE_DIR / "tasks/codegraph_engine.yml"
RETIREMENT_TASKS = ROLE_DIR / "tasks/codegraph_daemon.yml"
AGENT_TOOLS_DEFAULTS = ROLE_DIR / "defaults/main.yml"
MANAGED = "agent_tools_manage_codegraph_daemon | bool"
REAL_RUN = "not ansible_check_mode"
ENGINE_UNIT = "{{ agent_tools_codegraph_engine_unit }}"
RETIRED_UNIT_PATH = (
    "{{ ansible_env.HOME }}/.config/systemd/user/codegraph-daemon.service"
)
CHANGE_TRIGGERS = (
    "agent_tools_codegraph_engine_staged.changed | default(false) or "
    "agent_tools_codegraph_engine_unit_write.changed | default(false) or "
    "agent_tools_codegraph_engine_resources.changed | default(false)"
)
HAND_OFF_ARGS = {
    "name": ENGINE_UNIT,
    "enabled": False,
    "state": "stopped",
    "daemon_reload": True,
}
RETIRED_STOP_ARGS = {
    "name": "codegraph-daemon.service",
    "scope": "user",
    "enabled": False,
    "state": "stopped",
}
RETIRED_REMOVE_ARGS = {"path": RETIRED_UNIT_PATH, "state": "absent"}
REPORT_FIELDS = (
    "host",
    "service",
    "user",
    "group",
    "managed",
    "check_mode",
    "architecture",
    "binary_arch",
    "binary_sha256",
    "binary_changed",
    "unit_changed",
    "resources_changed",
    "memory_high",
    "memory_max",
    "memory_swap_max",
    "runtime_rc",
    "stray_owner_processes",
    "action",
    "outcome",
)


def _engine_task(name: str) -> YamlTask:
    """Return one task from the engine entry point."""
    return find_yaml_task(load_yaml_tasks(ENGINE_TASKS), name)


def _retirement_task(name: str) -> YamlTask:
    """Return one task from the user-unit retirement file."""
    return find_yaml_task(load_yaml_tasks(RETIREMENT_TASKS), name)


def test_role_imports_the_user_unit_retirement_last() -> None:
    """The owner-scoped role must end by retiring the old user unit.

    The import stays unconditional: retirement must run whether or not the
    dedicated engine is managed, because a surviving user unit would keep an
    engine on the owner's inotify quota either way.

    """
    import_task = load_yaml_tasks(AGENT_TOOLS_TASKS)[-1]
    assert import_task.get("ansible.builtin.import_tasks") == "codegraph_daemon.yml", (
        "the role must import the user-unit retirement as its final step"
    )
    assert "when" not in import_task, "the retirement import must stay unconditional"


def test_engine_management_is_enabled_by_default() -> None:
    """Protect the management switch and the architecture defaults.

    Production hosts must own the engine, clients must follow that switch,
    and the architecture map must resolve the two supported hosts to their
    binaries and every other host to an explicit empty sentinel.

    """
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    assert defaults["agent_tools_manage_codegraph_daemon"] is True, (
        "production hosts must manage the resident CodeGraph engine by default"
    )
    assert defaults["agent_tools_use_codegraph_daemon"] == (
        "{{ agent_tools_manage_codegraph_daemon }}"
    ), "client engine opt-in must follow engine management by default"
    assert defaults["agent_tools_codegraph_daemon_binary_arch_map"] == {
        "x86_64": "x64",
        "aarch64": "arm64",
    }, "the engine must select its native binary for each supported architecture"
    assert defaults["agent_tools_codegraph_daemon_binary_arch"] == (
        "{{ agent_tools_codegraph_daemon_binary_arch_map[ansible_architecture] "
        "| default('') }}"
    ), "unsupported architectures must resolve to an explicit empty sentinel"


def test_engine_unit_is_a_root_owned_system_unit() -> None:
    """The unit must live in the system manager's directory, owned by root.

    A user unit would charge the engine's watches to the owner again. The
    architecture gate must refuse an unsupported host before the unit exists.

    """
    unit = _engine_task("Install the CodeGraph engine system unit")
    copy_args = task_module(unit, "ansible.builtin.copy")
    assert copy_args["dest"] == f"/etc/systemd/system/{ENGINE_UNIT}", (
        "the engine unit must be installed for the system manager"
    )
    assert (copy_args["owner"], copy_args["group"], copy_args["mode"]) == (
        "root",
        "root",
        "0644",
    ), "only root may change the engine's unit definition"
    assert unit["register"] == "agent_tools_codegraph_engine_unit_write", (
        "the unit must register under a name that cannot shadow the unit constant"
    )

    gate = _engine_task("Verify CodeGraph engine host architecture")
    gate_args = task_module(gate, "ansible.builtin.assert")
    assert (
        gate_args["that"] == "agent_tools_codegraph_daemon_binary_arch | length > 0"
    ), "an unsupported architecture must fail before the unit is written"
    assert "[codegraph-daemon-unsupported-architecture]" in str(
        gate_args["fail_msg"]
    ), "the architecture gate must name its stable failure category"
    assert gate["when"] == MANAGED, "the gate must run only while the engine is managed"


def test_engine_probe_uses_the_system_manager() -> None:
    """The runtime probe must ask the system manager, not the owner's.

    Only 0, 3 and 4 are documented states; every other status must fail the
    role rather than be read as a stopped engine.

    """
    probe = _engine_task("Check CodeGraph engine runtime state")
    argv = task_module(probe, "ansible.builtin.command")["argv"]
    assert argv == ["systemctl", "is-active", ENGINE_UNIT], (
        "the probe must query the system unit without --user"
    )
    assert probe["changed_when"] is False, "the probe must be observational"
    assert probe["failed_when"] == (
        "agent_tools_codegraph_engine_runtime_state.rc not in [0, 3, 4]"
    ), "an undocumented probe status must fail the role"


def test_engine_restart_is_limited_to_change_triggers() -> None:
    """An active engine restarts only after a staged, unit or drop-in change."""
    restart = _engine_task("Restart changed CodeGraph engine service")
    start = _engine_task("Start stopped CodeGraph engine service")
    assert restart["when"] == [
        MANAGED,
        REAL_RUN,
        "agent_tools_codegraph_engine_runtime_state.rc == 0",
        CHANGE_TRIGGERS,
    ], "only a changed binary, unit or drop-in may restart an active engine"
    assert start["when"] == [
        MANAGED,
        REAL_RUN,
        "agent_tools_codegraph_engine_runtime_state.rc in [3, 4]",
    ], "only a documented stopped state may be started"
    for task in (restart, start):
        args = task_module(task, "ansible.builtin.systemd")
        assert "scope" not in args, (
            "the engine lifecycle must target the system manager"
        )


def test_engine_reload_and_enable_target_the_system_manager() -> None:
    """Reload follows a definition change; enable follows management."""
    reload_task = _engine_task("Reload system units for the CodeGraph engine")
    enable_task = _engine_task("Enable CodeGraph engine service")
    assert task_module(reload_task, "ansible.builtin.systemd") == {
        "daemon_reload": True
    }, "the reload must target the system manager"
    assert reload_task["when"] == [
        MANAGED,
        REAL_RUN,
        (
            "agent_tools_codegraph_engine_unit_write.changed | default(false) or "
            "agent_tools_codegraph_engine_resources.changed | default(false)"
        ),
    ], "the reload must follow only a unit or drop-in change"
    assert task_module(enable_task, "ansible.builtin.systemd") == {
        "name": ENGINE_UNIT,
        "enabled": True,
    }, "the engine must be enabled in the system manager"
    assert enable_task["when"] == [MANAGED, REAL_RUN], (
        "enablement must follow management and stay out of check mode"
    )


def test_released_engine_is_stopped_but_its_artefacts_kept() -> None:
    """Disabling management stops an existing unit and keeps the staged binary."""
    probe = _engine_task("Check the CodeGraph engine system unit file")
    disable = _engine_task("Stop and disable the CodeGraph engine service")
    assert task_module(probe, "ansible.builtin.stat")["path"] == (
        f"/etc/systemd/system/{ENGINE_UNIT}"
    ), "the hand-off must look for the system unit before stopping it"
    assert probe["when"] == f"not ({MANAGED})", (
        "the unit probe must run only when management is disabled"
    )
    assert task_module(disable, "ansible.builtin.systemd") == HAND_OFF_ARGS, (
        "the hand-off must stop the engine without touching its artefacts"
    )
    assert disable["when"] == [
        f"not ({MANAGED})",
        "agent_tools_codegraph_engine_unit_file.stat.exists",
        REAL_RUN,
    ], "the hand-off must preserve absent-unit and check-mode safety"


def test_stray_owner_engines_fail_the_run_without_being_killed() -> None:
    """An owner process still serving an engine must be reported, not killed.

    ``pgrep`` exits 1 for "no match", the healthy case, and 0 when it finds a
    process. Every other status is a probe error. The role must never signal a
    process itself: the operator decides per PID.

    """
    probe = _engine_task("List owner processes still running a CodeGraph engine")
    verdict = _engine_task(
        "Require no owner process to keep running the retired engine"
    )
    argv = typ.cast("list[str]", task_module(probe, "ansible.builtin.command")["argv"])
    assert argv[:3] == ["pgrep", "-u", "{{ agent_tools_user }}"], (
        "the probe must look only at the owner's processes"
    )
    assert argv[-1].endswith("--serve([[:space:]]|$)"), (
        "the serve argument must end at whitespace, so --serverMode and "
        "--server-port do not count as a stray engine"
    )
    assert probe["failed_when"] == (
        "agent_tools_codegraph_stray_engine.rc not in [0, 1]"
    ), "a pgrep error must fail rather than read as a clean host"
    assert task_module(verdict, "ansible.builtin.assert")["that"] == (
        "agent_tools_codegraph_stray_engine.rc == 1"
    ), "only pgrep's no-match status may pass the stray check"
    assert "[codegraph-engine-stray-owner-process]" in str(
        task_module(verdict, "ansible.builtin.assert")["fail_msg"]
    ), "the stray check must name its stable failure category"
    # Nested tasks too: most of the entry point's work sits in blocks.
    modules = {
        key for task in iter_yaml_tasks(load_yaml_tasks(ENGINE_TASKS)) for key in task
    }
    assert not modules & {"community.general.pkill", "ansible.builtin.shell"}, (
        "the engine entry point must never kill a process"
    )


def test_stray_probe_pattern_matches_only_a_complete_serve_argument() -> None:
    """The stray-engine pattern must not match an unrelated process.

    ``pgrep -f`` matches the pattern against the whole command line, so the
    serve argument has to be terminated by whitespace or the end of the line.
    A TypeScript language server started with ``--serverMode`` carries a
    worktree or ``node_modules`` path that can contain ``codegraph-server``,
    and a pattern without the trailing boundary fails the converge on it.
    """
    probe = _engine_task("List owner processes still running a CodeGraph engine")
    pattern = typ.cast(
        "list[str]", task_module(probe, "ansible.builtin.command")["argv"]
    )[-1]
    # `pgrep` reads a POSIX extended regular expression, where `[[:space:]]`
    # is one character class. Python's `re` has no such class and parses it as
    # a nested set, so translate it before matching here.
    python_pattern = pattern.replace("[[:space:]]", r"[ \t\n\r\f\v]")
    serves_an_engine = (
        "codegraph-server --serve",
        "codegraph-server --serve --port 3000",
        "/opt/codegraph/bin/codegraph-server --serve",
        "node /home/owner/node_modules/codegraph-server/dist/index.js --serve",
    )
    unrelated = (
        (
            "node /home/owner/worktrees/codegraph-server/node_modules/typescript"
            "/lib/tsserver.js --serverMode"
        ),
        "/opt/codegraph/bin/codegraph-server --server-port 3000",
        "/opt/codegraph/bin/codegraph-server",
    )
    assert all(
        re.search(python_pattern, command_line) for command_line in serves_an_engine
    ), "a serving engine must still be reported"
    assert not any(
        re.search(python_pattern, command_line) for command_line in unrelated
    ), "an unrelated process must not fail the converge as a stray engine"
    # The old pattern, kept so these cases provably discriminate against it
    # rather than passing because they carry no `codegraph-server` at all.
    unanchored = r"codegraph-server.*[ \t\n\r\f\v]--serve"
    assert any(re.search(unanchored, command_line) for command_line in unrelated), (
        "the unrelated cases must be ones the unanchored pattern wrongly matched"
    )


def test_retired_user_unit_is_stopped_before_removal() -> None:
    """The user unit must stop before its file and drop-ins are removed.

    Removing the file first would orphan a running engine with no unit for the
    user manager to track. Check mode must leave everything in place.

    """
    tasks = load_yaml_tasks(RETIREMENT_TASKS)
    probe = _retirement_task("Check the retired CodeGraph daemon user unit")
    block = _retirement_task("Retire the CodeGraph daemon user unit")
    stop = _retirement_task("Stop and disable the retired CodeGraph daemon user unit")
    remove = _retirement_task("Remove the retired CodeGraph daemon user unit")
    assert task_module(probe, "ansible.builtin.stat")["path"] == RETIRED_UNIT_PATH, (
        "retirement must look for the old user unit first"
    )
    assert block["when"] == [
        "agent_tools_codegraph_retired_unit.stat.exists",
        REAL_RUN,
    ], "retirement must run only for an existing unit outside check mode"
    assert task_module(stop, "ansible.builtin.systemd") == RETIRED_STOP_ARGS, (
        "the retired unit must be stopped and disabled in the user manager"
    )
    assert task_module(remove, "ansible.builtin.file") == RETIRED_REMOVE_ARGS, (
        "the retired unit file must be removed"
    )
    block_tasks = typ.cast("list[YamlTask]", block["block"])
    names = [task["name"] for task in block_tasks]
    assert names.index(stop["name"]) < names.index(remove["name"]), (
        "the user unit must stop before its file is removed"
    )
    assert tasks.index(probe) < tasks.index(block), (
        "the unit must be probed before the retirement block runs"
    )


def test_engine_reports_its_lifecycle_decision() -> None:
    """One verbosity-1 record must carry every documented decision field."""
    report = _engine_task("Report CodeGraph engine service decision")
    args = task_module(report, "ansible.builtin.debug")
    message = str(args["msg"])
    missing = tuple(field for field in REPORT_FIELDS if f"{field}=" not in message)
    assert args["verbosity"] == 1, "the record must stay behind the verbosity switch"
    assert not missing, f"the lifecycle record is missing stable fields: {missing!r}"
