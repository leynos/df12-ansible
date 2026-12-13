"""Wiring of the launcher's and the migration's telemetry into the role.

The launcher gets its own copy of the emitter package, owned by the owner, and
the Lody storage migration emits one record per phase through the installed
command. These tests pin that wiring without a systemd host; Molecule's
``rocky10-codegraph-daemon`` scenario proves it end to end.

Run with::

    make test
"""

from __future__ import annotations

import shlex
import typing as typ

from codegraph_telemetry_support import telemetry_module
from conftest import REPO_ROOT
from test_agent_tools_codegraph_telemetry_role import _content, _directives
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
TELEMETRY_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/codegraph_telemetry.yml")
PHASE_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/codegraph_telemetry_phase.yml")
MIGRATE_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/lody_storage_migrate.yml")
LAUNCHER_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/codegraph_launcher.yml")
cli = telemetry_module("codegraph_sampler", "cli")


def test_shared_storage_off_leaves_the_mount_point_out() -> None:
    """Without shared storage the sampler is not told to expect a mount."""
    task = find_yaml_task(
        TELEMETRY_TASKS, "Name the Lody mount point the sampler observes"
    )
    fact = typ.cast("dict[str, str]", task["ansible.builtin.set_fact"])
    text = fact["agent_tools_codegraph_telemetry_mount_point"]
    assert "agent_tools_lody_shared_storage_enabled" in text, (
        "the mount point depends on the shared-storage setting"
    )
    unit = _content("Install the CodeGraph telemetry sampler service")
    argv = shlex.split(_directives(unit)["ExecStart"])[3:]
    # The rendered mount point is empty when shared storage is off.
    argv[-1] = "--lody-mount-point="
    options = cli.parse(argv)
    assert options.lody_mount_point is None, "an empty mount point means none"


def test_the_launcher_copy_of_the_package_belongs_to_the_owner() -> None:
    """The launcher's directory is the owner's, so its package copy is too."""
    include = find_yaml_task(
        LAUNCHER_TASKS,
        "Install the telemetry emitter package for the managed CodeGraph launcher",
    )
    variables = typ.cast("dict[str, str]", include["vars"])
    assert variables["agent_tools_telemetry_package_owner"] == "{{ agent_tools_user }}", (
        "the launcher's package copy is owned by the owner"
    )
    assert "agent_tools_codegraph_telemetry_enabled | bool" in str(include["when"]), (
        "the launcher package follows the telemetry setting"
    )


def test_the_launcher_module_list_includes_its_telemetry_module() -> None:
    """The launcher's support-module list names the telemetry module."""
    task = find_yaml_task(
        LAUNCHER_TASKS, "Install managed CodeGraph launcher support modules"
    )
    assert "telemetry.py" in typ.cast("list[str]", task["loop"]), (
        "codegraph_mcp/telemetry.py must be installed with the launcher"
    )


def test_every_migration_phase_is_timed_in_order_and_never_blocks() -> None:
    """Each phase starts a clock and emits once, in order, only for a migration."""
    names = [task.get("name", "") for task in MIGRATE_TASKS]
    for phase in ("quiesce", "copy", "permissions"):
        began = names.index(f"Note when the migration's {phase} phase began")
        took = names.index(f"Record how long the migration's {phase} phase took")
        assert began < took, f"the {phase} clock starts before it is read"
    ordered = [
        names.index(f"Record how long the migration's {phase} phase took")
        for phase in ("quiesce", "copy", "permissions")
    ]
    assert ordered == sorted(ordered), "the phases are reported in order"
    emit = find_yaml_task(
        PHASE_TASKS,
        "Record the duration of the migration phase {{ agent_tools_storage_phase }}",
    )
    assert emit["failed_when"] is False, "a phase record never fails the migration"
    assert emit["changed_when"] is False, "a phase record is never a change"


def test_the_emitter_is_installed_before_the_first_phase_is_timed() -> None:
    """The first migration is measured, so the emitter must already exist."""
    names = [task.get("name", "") for task in MIGRATE_TASKS]
    assert names.index(
        "Make the telemetry emitter available before the migration is timed"
    ) < names.index("Note when the migration's quiesce phase began"), (
        "the emitter is installed before the quiesce phase is timed"
    )
