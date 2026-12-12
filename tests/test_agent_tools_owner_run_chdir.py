"""Pin the working directory of every task that drops to another UID.

``ansible.builtin.command`` starts its ``runuser`` child in the play's
working directory, which over SSH is root's home. That directory is
``0550 root:root`` on Rocky Linux and is not searchable by the account the
task drops to. The suite pins the ``chdir: /`` guard across every task file
that drops a UID, rather than only the engine entry point, because the guard
is a property of the invocation and not of the command it runs.
"""

from pathlib import Path

from lody_storage_task_utils import workflow_tasks
from test_yaml_task_utils import (
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_tasks,
    task_module,
)

ROLE_DIR = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
)
ENGINE_TASKS = ROLE_DIR / "tasks/codegraph_engine.yml"
LODY_MIGRATE_TASKS = ROLE_DIR / "tasks/lody_storage_migrate.yml"
LODY_MANAGER_REFRESH_TASKS = ROLE_DIR / "tasks/lody_storage_manager_refresh.yml"

# Every task in the role that drops to another UID. The list is spelled out
# rather than discovered so that adding one is a reviewed change: each needs
# the `chdir: /` guard the test below pins, and a new one is exactly the place
# that guard gets forgotten. It is also the only record of the indirect case:
# the restart's `runuser` lives inside the command it installs, so the sweep
# below cannot find it by reading task argv.
OWNER_RUN_TASKS = {
    "Ensure the engine's CodeGraph state directory exists": ENGINE_TASKS,
    "Seed the engine's embedding cache from the owner's copy": ENGINE_TASKS,
    "Inspect the installed engine's shared libraries": ENGINE_TASKS,
    "Run the installed engine's argument parser": ENGINE_TASKS,
    "Copy the Lody data into the shared storage root": LODY_MIGRATE_TASKS,
    "Give the copied Lody tree the shared group": LODY_MIGRATE_TASKS,
    "Make every copied directory pass the shared group on": LODY_MIGRATE_TASKS,
    "Remove group write from the copied Lody tree": LODY_MIGRATE_TASKS,
    "Restart the owner's user manager when compile admission last read quiet": (
        LODY_MANAGER_REFRESH_TASKS
    ),
}


def test_every_task_that_drops_its_uid_starts_outside_root_home() -> None:
    """A ``runuser`` child must not inherit the play's working directory.

    Most commands never look at where they started, but GNU ``find`` does -- it
    saves the directory and returns to it before each ``-exec`` -- so it fails
    and the command never runs. On the migration that lands after the storage
    root has been filled, which strands the operator with a copy the next run
    refuses to reconcile. The guard is required of every ``runuser`` task
    rather than only of ``find``, because which commands care is an
    implementation detail. ``/`` is searchable by every account, and no task
    here reads a relative path.

    The list is asserted complete in both directions: every documented owner-run
    task must exist and carry ``chdir: /``, and no other task in the engine file
    or in any storage workflow phase may name ``runuser`` in its invocation
    without appearing above.

    The storage sweep follows the entry point's includes, because the workflow
    is now five phase files and the entry point holds only ``include_tasks``.
    The restart is the one documented task whose ``runuser`` cannot appear in
    the sweep at all: it lives in the command the role installs, not in task
    argv. Its ``chdir: /`` assertion above is therefore the whole guard here,
    and :mod:`test_lody_manager_refresh` pins the command that spawns it.
    """
    for name, path in OWNER_RUN_TASKS.items():
        task = find_yaml_task(load_yaml_tasks(path), name)
        assert task_module(task, "ansible.builtin.command").get("chdir") == "/", (
            f"{name!r} drops its UID, so it must set chdir: / or the child "
            "cannot enter the directory it inherits"
        )

    # The engine file is read whole; the storage workflow is flattened from
    # its entry point, so a task added to a phase is in scope as soon as the
    # phase is included.
    swept_tasks = list(iter_yaml_tasks(load_yaml_tasks(ENGINE_TASKS)))
    swept_tasks.extend(workflow_tasks())
    for task in swept_tasks:
        command = task.get("ansible.builtin.command")
        if not isinstance(command, dict):
            continue
        # Both the direct form and the `bash -c` form spell `runuser` inside
        # the invocation, so search the whole mapping, not just an argv list.
        if "runuser" not in str(command):
            continue
        assert task["name"] in OWNER_RUN_TASKS, (
            f"{task['name']!r} runs runuser but is not in OWNER_RUN_TASKS; "
            "add it there and set chdir: /"
        )
