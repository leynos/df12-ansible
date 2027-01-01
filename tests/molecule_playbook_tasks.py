"""Read the tasks that a Molecule playbook, or a role, would run.

Contract tests use this to ask what a scenario does without running it. Nested
``block`` sections are flattened; imported playbooks and included task files are
followed. A file whose name is known only at run time cannot be.
"""

import collections.abc as cabc
import typing as typ
from pathlib import Path

import yaml

NESTED_TASK_KEYS = ("block", "rescue", "always")
IMPORT_PLAYBOOK_KEYS = ("ansible.builtin.import_playbook", "import_playbook")
TASK_FILE_KEYS = (
    "ansible.builtin.include_tasks",
    "ansible.builtin.import_tasks",
    "include_tasks",
    "import_tasks",
)
# The order in which Ansible runs them, whatever order a play declares.
PLAY_SECTIONS = ("pre_tasks", "tasks", "post_tasks")
TASK_FILE_SUFFIXES = (".yml", ".yaml")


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


def _included_file(task: dict[str, object], source: Path) -> Path | None:
    """Return the task file that *task* includes, when it can be known.

    Returns
    -------
    pathlib.Path | None
        ``None`` for any other task, and for a name that no file beside
        *source* has, such as one that holds a template.
    """
    for value in (task[key] for key in TASK_FILE_KEYS if key in task):
        name = value.get("file") if isinstance(value, dict) else value
        path = source.parent / str(name)
        if path.is_file():
            return path
    return None


def _flatten_tasks(
    tasks: object, source: Path, above: tuple[Path, ...] = ()
) -> cabc.Iterator[dict[str, object]]:
    """Yield leaf tasks in lexical order from nested sections and includes.

    Parameters
    ----------
    tasks
        A task list loaded from *source*.
    source
        File that the list comes from; includes are resolved beside it.
    above
        Files whose includes led here. One that includes itself is read once.

    Yields
    ------
    dict[str, object]
        Each leaf task mapping. An include is yielded too, ahead of what its
        file holds.
    """
    for task in _task_mappings(tasks):
        nested_sections = _nested_task_sections(task)
        for section in nested_sections:
            yield from _flatten_tasks(section, source, above)
        if nested_sections:
            continue
        yield task
        included = _included_file(task, source)
        if included is not None and included.resolve() not in above:
            below = (*above, included.resolve())
            yield from _flatten_tasks(_yaml_list(included), included, below)


def play_tasks(path: Path) -> list[dict[str, object]]:
    """Return every leaf task of a prepare playbook in lexical order.

    Parameters
    ----------
    path
        Playbook to parse.

    Returns
    -------
    list[dict[str, object]]
        Flattened ``pre_tasks``, ``tasks`` and ``post_tasks`` of each play in
        turn. See :func:`play_tasks_with_guards` for why that lexical order
        is not Ansible's execution order.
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


def _plays(path: Path) -> cabc.Iterator[tuple[dict[str, object], Path, bool]]:
    """Yield a playbook's plays, with each imported playbook's in its place.

    Yields
    ------
    tuple[dict[str, object], pathlib.Path, bool]
        Each play in the order Ansible runs them, the file that holds it, and
        whether a condition on an import could skip it. An import that names
        no file raises, as it would in Ansible.
    """
    for play in _task_mappings(_yaml_list(path)):
        imported = [play[key] for key in IMPORT_PLAYBOOK_KEYS if key in play]
        if not imported:
            yield play, path, False
            continue
        for inner, source, conditional in _plays(path.parent / str(imported[0])):
            yield inner, source, conditional or "when" in play


def unconditional_tasks(path: Path) -> list[dict[str, object]]:
    """Return the tasks that a playbook runs whatever its conditions decide.

    Parameters
    ----------
    path
        Playbook to parse.

    Returns
    -------
    list[dict[str, object]]
        The tasks that stand directly in a play and have no ``when``, in
        plays that no import makes conditional. A task inside a ``block`` is
        left out, because an earlier failure there can skip it.
    """
    return [
        task
        for play, _source, conditional in _plays(path)
        if not conditional
        for section in PLAY_SECTIONS
        for task in _task_mappings(play.get(section))
        if "when" not in task and not _nested_task_sections(task)
    ]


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
    for play, source, _conditional in _plays(path):
        for section in PLAY_SECTIONS:
            for top_level in _task_mappings(play.get(section)):
                guard = len(collected)
                leaves = _flatten_tasks([top_level], source)
                collected.extend((leaf, guard) for leaf in leaves)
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
        for path in sorted((role / "tasks").rglob("*"))
        if path.suffix in TASK_FILE_SUFFIXES
        for task in _flatten_tasks(_yaml_list(path), path)
    ]
