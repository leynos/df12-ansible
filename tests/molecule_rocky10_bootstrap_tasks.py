"""Read the task file that the shared Rocky 10 repository bootstrap runs.

:mod:`molecule_rocky10_bootstrap_contract` judges the scenarios that include the
bootstrap. This module answers only what the included file does.
"""

import typing as typ

import yaml
from molecule_rocky10_bootstrap_contract import REPO_ROOT

SHARED_TASKS_FILE = (
    "ansible/ansible_collections/df12/agent_configs/roles/"
    "molecule_support/tasks/rocky10_repo_bootstrap.yml"
)
REWRITE_MODULE = "df12.agent_configs.molecule_rocky_repo_rewrite"


def load_shared_tasks() -> list[dict[str, object]]:
    """Return the task list from the collection support role.

    Returns
    -------
    list[dict[str, object]]
        The shared bootstrap tasks.

    Raises
    ------
    ValueError
        Raised when the shared task file is empty or not a task list.
    """
    tasks = yaml.safe_load((REPO_ROOT / SHARED_TASKS_FILE).read_text(encoding="utf-8"))
    if not isinstance(tasks, list) or not tasks:
        message = f"{SHARED_TASKS_FILE} must define a non-empty task list"
        raise ValueError(message)
    return typ.cast("list[dict[str, object]]", tasks)


def module_args(task: dict[str, object], module: str) -> dict[str, object]:
    """Return *task*'s argument mapping for *module*, asserting it is present.

    Parameters
    ----------
    task
        Task mapping to inspect.
    module
        Fully-qualified module name.

    Returns
    -------
    dict[str, object]
        The module's argument mapping.

    Raises
    ------
    TypeError
        Raised when the task does not use the requested module.
    """
    args = task.get(module)
    if not isinstance(args, dict):
        message = f"{SHARED_TASKS_FILE} task {task.get('name')!r} must use {module}"
        raise TypeError(message)
    return typ.cast("dict[str, object]", args)


def rewrite_task() -> dict[str, object]:
    """Return the shared bootstrap's single repository-rewrite task.

    Returns
    -------
    dict[str, object]
        The task that calls the batched rewrite module.

    Raises
    ------
    ValueError
        Raised when the shared task file does not hold exactly one such task.
    """
    tasks = [task for task in load_shared_tasks() if REWRITE_MODULE in task]
    if len(tasks) != 1:
        message = f"{SHARED_TASKS_FILE} must call {REWRITE_MODULE} exactly once"
        raise ValueError(message)
    return tasks[0]


def bootstrap_replacements() -> list[tuple[str, str]]:
    """Return the shared bootstrap's ``(regexp, replace)`` pairs.

    Returns
    -------
    list[tuple[str, str]]
        Every substitution the shared task file applies, in order.

    Raises
    ------
    TypeError
        Raised when the task does not pass a list of substitutions.
    """
    substitutions = module_args(rewrite_task(), REWRITE_MODULE).get("substitutions")
    if not isinstance(substitutions, list):
        message = f"{SHARED_TASKS_FILE} must pass a list of substitutions"
        raise TypeError(message)
    return [
        (str(item["regexp"]), str(item["replace"]))
        for item in typ.cast("list[dict[str, object]]", substitutions)
    ]
