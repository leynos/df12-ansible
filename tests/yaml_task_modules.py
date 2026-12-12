"""Identify the module each Ansible task invokes.

Ansible reads a task mapping as a set of task keywords plus exactly one module
key, so the module is whichever key is not a keyword. These helpers make that
reading explicit: a role-contract test can sweep a task file for every module
it calls instead of matching module names against raw file text.

This module is separate from ``test_yaml_task_utils`` because that module is
the generic entry point for loading and searching task files, while this one
owns a single question about a task's shape. Keeping them apart preserves that
module's line budget as its traversal helpers grow.

Public API
----------
TASK_KEYWORDS
    The Ansible task keywords that may sit beside a task's module key.

task_module_key(task)
    Return the module name a task invokes.  Raises ``AssertionError`` when a
    task does not invoke exactly one module.

iter_task_modules(tasks)
    Generator that yields ``(module name, task)`` pairs for every task that
    invokes a module, skipping pure ``block``/``rescue``/``always``
    containers.

Private helpers
---------------
_module_keys(task)
    Return the task keys that could name a module.
"""

import collections.abc as cabc

from test_yaml_task_utils import YamlTask, iter_yaml_tasks

# Ansible's own task keywords.  A task mapping holds these alongside exactly
# one module key, so the module key is whatever is left over.  The set covers
# the keywords the repository's roles actually use; ``block``, ``rescue``, and
# ``always`` are present because they mark a container rather than a module.
# https://docs.ansible.com/ansible/latest/reference_appendices/playbooks_keywords.html
TASK_KEYWORDS = frozenset({
    "always",
    "args",
    "become",
    "become_exe",
    "become_flags",
    "become_method",
    "become_user",
    "block",
    "changed_when",
    "check_mode",
    "collections",
    "connection",
    "debugger",
    "delay",
    "delegate_facts",
    "delegate_to",
    "diff",
    "environment",
    "failed_when",
    "gather_facts",
    "ignore_errors",
    "ignore_unreachable",
    "loop",
    "loop_control",
    "name",
    "no_log",
    "notify",
    "poll",
    "register",
    "rescue",
    "retries",
    "run_once",
    "tags",
    "until",
    "vars",
    "when",
    "with_dict",
    "with_fileglob",
    "with_first_found",
    "with_flattened",
    "with_items",
    "with_nested",
    "with_random_choice",
    "with_sequence",
    "with_subelements",
    "with_together",
})


def task_module_key(task: YamlTask) -> str:
    """Return the module name a task invokes.

    Ansible reads a task mapping as a set of keywords plus one module key, so
    the module is whichever key is not in ``TASK_KEYWORDS``.  Both the short
    (``command``) and fully-qualified (``ansible.builtin.command``) spellings
    are returned unchanged, as is the module named by an ``action`` mapping.

    Parameters
    ----------
    task : YamlTask
        The parsed Ansible task mapping to inspect.

    Returns
    -------
    str
        Module name the task invokes.

    Raises
    ------
    AssertionError
        If the task invokes no module, or invokes more than one.
    """
    match task.get("action"):
        case str() as action:
            return action.strip().split(maxsplit=1)[0]
        case {"module": str() as module}:
            return module
    module_keys = _module_keys(task)
    if len(module_keys) != 1:
        message = (
            f"task {task.get('name')!r} must invoke exactly one module; "
            f"found {sorted(module_keys)!r}"
        )
        raise AssertionError(message)
    return module_keys[0]


def _module_keys(task: YamlTask) -> list[str]:
    """Return the task keys that could name a module.

    Returns
    -------
    list[str]
        Task keys that are neither task keywords, nor ``action``, nor a
        ``with_*`` loop keyword.
    """
    return [
        key
        for key in task
        if key not in TASK_KEYWORDS and key != "action" and not key.startswith("with_")
    ]


def iter_task_modules(tasks: list[YamlTask]) -> cabc.Iterator[tuple[str, YamlTask]]:
    """Yield ``(module name, task)`` for every module-invoking task.

    Parameters
    ----------
    tasks : list[YamlTask]
        Top-level task mappings from a parsed Ansible task file.

    Yields
    ------
    tuple[str, YamlTask]
        Module name the task invokes, paired with the task itself.  Containers
        that hold only ``block``/``rescue``/``always`` sections are skipped
        because they invoke nothing.

    Raises
    ------
    AssertionError
        If a module-invoking task invokes more than one module.
    """
    for task in iter_yaml_tasks(tasks):
        if not _module_keys(task) and not task.get("action"):
            continue
        yield task_module_key(task), task
