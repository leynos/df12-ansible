"""Read the tasks that a Molecule playbook, or a role, would run.

Contract tests use this to ask what a scenario does without running it. Nested
``block`` sections are flattened and imported playbooks are followed.
"""

import collections.abc as cabc
import typing as typ
from pathlib import Path

import yaml

NESTED_TASK_KEYS = ("block", "rescue", "always")
IMPORT_PLAYBOOK_KEYS = ("ansible.builtin.import_playbook", "import_playbook")


def _task_mappings(tasks: object) -> cabc.Iterator[dict[str, object]]:
    """Yield the mapping entries of a YAML task list.

    Parameters
    ----------
    tasks
        A task list loaded from a playbook, or any non-list placeholder.

    Yields
    ------
    dict[str, object]
        Each mapping entry, in document order. A non-list value yields
        nothing and non-mapping entries are skipped, so a malformed fixture
        degrades to "no tasks" rather than raising.
    """
    if not isinstance(tasks, list):
        return
    for entry in typ.cast("list[object]", tasks):
        if isinstance(entry, dict):
            yield typ.cast("dict[str, object]", entry)


def _nested_task_sections(task: dict[str, object]) -> tuple[list[object], ...]:
    """Return a task's list-valued ``block``, ``rescue`` and ``always`` sections.

    Parameters
    ----------
    task
        Task mapping to inspect.

    Returns
    -------
    tuple[list[object], ...]
        Each list-valued nested section, in the order the keys are declared
        in :data:`NESTED_TASK_KEYS`. Empty for an ordinary leaf task.
    """
    return tuple(
        typ.cast("list[object]", section)
        for section in (task.get(key) for key in NESTED_TASK_KEYS)
        if isinstance(section, list)
    )


def _flatten_tasks(tasks: object) -> cabc.Iterator[dict[str, object]]:
    """Yield leaf tasks in lexical order from nested task sections.

    Yields
    ------
    dict[str, object]
        Each leaf task mapping.
    """
    for task in _task_mappings(tasks):
        nested_sections = _nested_task_sections(task)
        if not nested_sections:
            yield task
            continue
        for section in nested_sections:
            yield from _flatten_tasks(section)


def play_tasks(path: Path) -> list[dict[str, object]]:
    """Return every leaf task of a prepare playbook in lexical order.

    Parameters
    ----------
    path
        Playbook to parse.

    Returns
    -------
    list[dict[str, object]]
        Flattened ``pre_tasks`` then ``tasks`` across all plays, in the order
        the keys are declared. See :func:`play_tasks_with_guards` for why
        that lexical order is not Ansible's execution order.
    """
    return [task for task, _guard in play_tasks_with_guards(path)]


def _yaml_list(path: Path) -> list[object]:
    """Return a YAML document's top-level list, or an empty list.

    Returns
    -------
    list[object]
        The parsed sequence, or an empty list when the document is not a
        sequence. Parser errors propagate.
    """
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, list):
        return []
    return typ.cast("list[object]", document)


def _plays(path: Path) -> cabc.Iterator[dict[str, object]]:
    """Yield a playbook's plays, with each imported playbook's in its place.

    Yields
    ------
    dict[str, object]
        Each play, in the order Ansible runs them. An import that names no
        file raises, as it would in Ansible.
    """
    for play in _task_mappings(_yaml_list(path)):
        imported = [play[key] for key in IMPORT_PLAYBOOK_KEYS if key in play]
        if imported:
            yield from _plays(path.parent / str(imported[0]))
        else:
            yield play


def _play_task_sections(play: dict[str, object]) -> tuple[object, object]:
    """Return a play's task-bearing sections in declaration order.

    Returns
    -------
    tuple[object, object]
        ``pre_tasks`` then ``tasks``, unvalidated: ``_task_mappings``
        discards anything that is not a list of mappings.
    """
    return play.get("pre_tasks"), play.get("tasks")


def _extend_guarded_tasks(
    collected: list[tuple[dict[str, object], int]],
    tasks: object,
) -> None:
    """Append one section's leaves, each paired with its guarding index.

    Extends *collected* in place; *tasks* may be any value
    ``_task_mappings`` will discard.
    """
    for top_level in _task_mappings(tasks):
        guard_index = len(collected)
        collected.extend((leaf, guard_index) for leaf in _flatten_tasks([top_level]))


def play_tasks_with_guards(path: Path) -> list[tuple[dict[str, object], int]]:
    """Return each leaf task paired with its enclosing task's start index.

    Parameters
    ----------
    path
        Playbook to parse.

    Returns
    -------
    list[tuple[dict[str, object], int]]
        Each flattened leaf task and the flattened index at which its
        outermost top-level task begins. A top-level leaf guards itself.
        Ansible can enter a ``block`` and fail before reaching a task declared
        inside it, then run ``rescue``; and ``always`` runs regardless. So a
        bootstrap nested in the same construct as a DNF task is not
        guaranteed to have run first, and the construct's start is the only
        position that is.
    """
    collected: list[tuple[dict[str, object], int]] = []
    for play in _plays(path):
        for section in _play_task_sections(play):
            _extend_guarded_tasks(collected, section)
    return collected


def role_tasks(role: Path) -> list[dict[str, object]]:
    """Return every leaf task below a role's ``tasks`` directory.

    Parameters
    ----------
    role
        Role directory.

    Returns
    -------
    list[dict[str, object]]
        Flattened tasks of every task file, whether or not ``main`` reaches
        it. Empty when the role has no tasks.
    """
    return [
        task
        for path in sorted((role / "tasks").rglob("*.yml"))
        for task in _flatten_tasks(_yaml_list(path))
    ]
