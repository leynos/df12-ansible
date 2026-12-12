"""Reach the tasks inside the shared Lody storage workflow.

``lody_storage.yml`` is the entry point: one guarded ``block`` that includes
the workflow's phases in order. Each phase file owns one reason to change --
plan, capability, migration, mount, owner-manager refresh -- while the entry
point's ``vars`` and ``when`` reach every one of them, because ``include_tasks``
inherits both.

The migration and permission contract tests reach across the whole workflow, so
the lookup lives here rather than being duplicated in each module. Ordering
claims span phases, so :func:`block_names` follows the includes in the order
the entry point runs them and reports every task name as one document. A test
that needs one phase's own text reads that file directly.
"""

import typing as typ
from pathlib import Path

from conftest import REPO_ROOT
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_tasks,
)

STORAGE_TASKS = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools"
    "/tasks/lody_storage.yml"
)
TASKS_DIR = STORAGE_TASKS.parent
ENTRY_TASK = "Manage shared Lody storage"
MIGRATE = "agent_tools_lody_storage_action == 'migrate'"
REAL_RUN = "not ansible_check_mode"


def _include_path(task: YamlTask) -> Path | None:
    """Return the task file an ``include_tasks`` task names, if it is one.

    Returns
    -------
    Path | None
        The included file, or ``None`` when the task is not an include.
    """
    include = task.get("ansible.builtin.include_tasks")
    if include is None:
        include = task.get("include_tasks")
    return TASKS_DIR / include if isinstance(include, str) else None


def phase_files() -> list[Path]:
    """Return the phase files the entry point includes, in run order.

    Returns
    -------
    list[Path]
        One path per ``include_tasks`` in the entry point's block.

    Examples
    --------
    >>> [path.name for path in phase_files()][:2]
    ['lody_storage_plan.yml', 'lody_storage_capability.yml']
    """
    entry = find_yaml_task(load_yaml_tasks(STORAGE_TASKS), ENTRY_TASK)
    block = typ.cast("list[YamlTask]", entry["block"])
    included = (_include_path(task) for task in block)
    return [path for path in included if path is not None]


def workflow_tasks() -> list[YamlTask]:
    """Return every task the storage workflow declares, in run order.

    Returns
    -------
    list[YamlTask]
        The entry point's non-include tasks followed by each phase file's
        tasks, flattened in the order the entry point runs them.

    Examples
    --------
    >>> names = [task["name"] for task in workflow_tasks()]
    >>> "Install the ACL and transfer helpers" in names
    True
    """
    tasks = [
        task
        for task in iter_yaml_tasks(load_yaml_tasks(STORAGE_TASKS))
        if _include_path(task) is None
    ]
    for path in phase_files():
        tasks.extend(load_yaml_tasks(path))
    return tasks


def block_task(name: str) -> YamlTask:
    """Return one task from the storage workflow by name.

    Parameters
    ----------
    name
        The task's ``name`` key, exactly as the workflow writes it.

    Returns
    -------
    YamlTask
        The task mapping, with its ``block`` or module arguments intact.

    Examples
    --------
    >>> provisioned = block_task(
    ...     "Provision the shared storage root for the migration"
    ... )
    >>> provisioned["ansible.builtin.file"]["mode"]
    '0700'
    """
    return find_yaml_task(workflow_tasks(), name)


def block_names() -> list[str]:
    """Return the storage workflow's task names in run order.

    Returns
    -------
    list[str]
        Every task name the workflow runs, top to bottom, across phases.

    Examples
    --------
    >>> "Provision the shared storage root for the migration" in block_names()
    True
    """
    return [str(task.get("name")) for task in workflow_tasks()]


def load_phase(name: str) -> list[YamlTask]:
    """Load one phase file by name.

    Parameters
    ----------
    name
        The phase file's name, for example ``"lody_storage_plan.yml"``.

    Returns
    -------
    list[YamlTask]
        The phase's tasks.
    """
    path = TASKS_DIR / name
    assert path in phase_files(), (  # ruff: ignore[assert] - test helper assertion
        f"{name} must be a phase of the workflow"
    )
    return load_yaml_tasks(path)


__all__ = [
    "ENTRY_TASK",
    "MIGRATE",
    "REAL_RUN",
    "STORAGE_TASKS",
    "TASKS_DIR",
    "block_names",
    "block_task",
    "load_phase",
    "phase_files",
    "workflow_tasks",
]
