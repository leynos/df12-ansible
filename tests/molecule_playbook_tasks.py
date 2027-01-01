"""Read the tasks that a Molecule playbook, or a role, would run.

Contract tests use this to ask what a scenario does without running it. Nested
``block`` sections are flattened; imported playbooks and included task files are
followed. A file whose name is known only at run time cannot be.

The readers only read, and a file that Ansible would refuse for its structure
raises ``TypeError`` here: an answer of "no tasks" must mean that there are none.
"""

import collections.abc as cabc
import typing as typ
from pathlib import Path

import yaml

ROLE_IMPORT = "ansible.builtin.import_role"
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
# Ansible runs ``never`` only on request; Molecule always skips the other two.
SKIPPING_TAGS = frozenset({"never", "notest", "molecule-notest"})
# A loop may have no items, and ``with_*`` is its older spelling.
LOOP_KEYS = ("loop", "with_")
# The only pattern that is sure to name every host, without an inventory.
EVERY_HOST = "all"
ACTION_KEYS = ("action", "local_action")
ROLE_TASK_DIRECTORIES = ("tasks", "handlers")


def _task_mappings(tasks: object, source: Path) -> cabc.Iterator[dict[str, object]]:
    """Yield the entries of a YAML list of tasks or plays.

    Parameters
    ----------
    tasks
        The list, or ``None`` for a section that is absent or empty.
    source
        File that holds it, for the error.

    Yields
    ------
    dict[str, object]
        Each entry, in document order.

    Raises
    ------
    TypeError
        If *tasks* is anything else, or an entry is not a mapping. Ansible
        refuses both, and to skip one could hide the task that matters.
    """
    if tasks is None:
        return
    if not isinstance(tasks, list):
        message = f"{source}: expected a list of tasks or plays, got {tasks!r}"
        raise TypeError(message)
    for entry in typ.cast("list[object]", tasks):
        if not isinstance(entry, dict):
            message = f"{source}: expected a task or a play, got {entry!r}"
            raise TypeError(message)
        yield typ.cast("dict[str, object]", entry)


def _nested_task_sections(task: dict[str, object]) -> tuple[object, ...]:
    """Return a task's ``block``, ``rescue`` and ``always`` sections.

    Parameters
    ----------
    task
        Task mapping to inspect.

    Returns
    -------
    tuple[object, ...]
        Each nested section that is not empty, in the order the keys are declared
        in :data:`NESTED_TASK_KEYS`. Empty for an ordinary leaf task.
    """
    return tuple(
        section
        for section in (task.get(key) for key in NESTED_TASK_KEYS)
        if section is not None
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


def _with_module_key(task: dict[str, object]) -> dict[str, object]:
    """Return *task* with the module that ``action`` names as its own key.

    Returns
    -------
    dict[str, object]
        The task itself when it does not use ``action`` or ``local_action``.
    """
    for action in (task[key] for key in ACTION_KEYS if key in task):
        match action:
            case str():
                module, _space, arguments = action.partition(" ")
                return {**task, module: arguments}
            case {"module": module, **options}:
                return {**task, str(module): options}
    return task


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
        Each leaf task mapping, with the module as a key even where the task
        names it under ``action``. An include is yielded too, ahead of what
        its file holds.
    """
    for task in _task_mappings(tasks, source):
        nested_sections = _nested_task_sections(task)
        for section in nested_sections:
            yield from _flatten_tasks(section, source, above)
        if nested_sections:
            continue
        leaf = _with_module_key(task)
        yield leaf
        included = _included_file(leaf, source)
        if included is not None and included.resolve() not in above:
            below = (*above, included.resolve())
            yield from _flatten_tasks(_document(included), included, below)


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
        turn, without the play's ``roles`` and ``handlers``. See
        :func:`play_tasks_with_guards` for why that lexical order is not
        Ansible's execution order.
    """
    return [
        task
        for play, source, _skippable in _plays(path)
        for section in PLAY_SECTIONS
        for task in _flatten_tasks(play.get(section), source)
    ]


def _document(path: Path) -> object:
    """Return a file's YAML document; parser errors propagate.

    Returns
    -------
    object
        ``None`` for an empty file, which holds no task.
    """
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _is_skippable(entry: dict[str, object]) -> bool:
    """Return whether a condition, a loop or a tag on *entry* could skip it.

    Returns
    -------
    bool
        True for any ``when`` or loop, which are not evaluated, for a tag in
        :data:`SKIPPING_TAGS`, whether the tags are a list or a comma-separated
        string, and for ``run_once``, which skips every host but one.
    """
    tags = entry.get("tags", ())
    names = tags if isinstance(tags, list) else str(tags).split(",")
    return (
        "when" in entry
        or "run_once" in entry
        or any(key.startswith(LOOP_KEYS) for key in entry)
        or not SKIPPING_TAGS.isdisjoint(str(name).strip() for name in names)
    )


def _plays(path: Path) -> cabc.Iterator[tuple[dict[str, object], Path, bool]]:
    """Yield a playbook's plays, with each imported playbook's in its place.

    Yields
    ------
    tuple[dict[str, object], pathlib.Path, bool]
        Each play in the order Ansible runs them, the file that holds it, and
        whether a condition or tag, on the play or on an import, could skip
        it. An import that names no file raises, as it would in Ansible.
    """
    for play in _task_mappings(_document(path), path):
        imported = [play[key] for key in IMPORT_PLAYBOOK_KEYS if key in play]
        if not imported:
            yield play, path, _is_skippable(play)
            continue
        for inner, source, skippable in _plays(path.parent / str(imported[0])):
            yield inner, source, skippable or _is_skippable(play)


def unconditional_tasks(path: Path) -> list[dict[str, object]]:
    """Return the tasks that an ordinary run of a playbook cannot skip.

    Parameters
    ----------
    path
        Playbook to parse.

    Returns
    -------
    list[dict[str, object]]
        The tasks that stand directly in a play for every host (``hosts:
        all``), where neither they, the play
        nor an import that leads to it has a ``when``, a loop, ``run_once`` or
        a tag that is skipped. A task inside a ``block`` is left out, because an
        earlier failure there can skip it.
    """
    return [
        task
        for play, source, skippable in _plays(path)
        if not skippable and play.get("hosts") == EVERY_HOST
        for section in PLAY_SECTIONS
        for task in _task_mappings(play.get(section), source)
        if not _is_skippable(task) and not _nested_task_sections(task)
    ]


def _listed_roles(play: dict[str, object], source: Path) -> list[dict[str, object]]:
    """Return a play's ``roles`` as the role imports that they amount to.

    Returns
    -------
    list[dict[str, object]]
        One ``import_role`` task for each entry, in order.

    Raises
    ------
    TypeError
        If the play, from *source*, lists its roles as anything but a list.
    """
    roles = play.get("roles")
    if roles is None:
        return []
    if not isinstance(roles, list):
        message = f"{source}: expected a list of roles, got {roles!r}"
        raise TypeError(message)
    return [{ROLE_IMPORT: entry} for entry in typ.cast("list[object]", roles)]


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
        position that is. A play's ``roles`` stand where Ansible runs them,
        between ``pre_tasks`` and ``tasks``, each as an ``import_role`` task.
        Its ``handlers`` stand straight after its first task, the earliest
        that one can run: any task may notify or flush them.
    """
    collected: list[tuple[dict[str, object], int]] = []
    for play, source, _skippable in _plays(path):
        before, *after = (play.get(section) for section in PLAY_SECTIONS)
        sections = (before, _listed_roles(play, source), *after)
        ordered = [task for tasks in sections for task in _task_mappings(tasks, source)]
        # Read even where no task could notify them, so that a fault is reported.
        handlers = [
            list(_flatten_tasks([handler], source))
            for handler in _task_mappings(play.get("handlers"), source)
        ]
        groups = [list(_flatten_tasks([task], source)) for task in ordered]
        for leaves in (*groups[:1], *(handlers if groups else ()), *groups[1:]):
            guard = len(collected)
            collected.extend((leaf, guard) for leaf in leaves)
    return collected


def role_tasks(role: Path) -> list[dict[str, object]]:
    """Return every leaf task of a role, its handlers included.

    Parameters
    ----------
    role
        Role directory.

    Returns
    -------
    list[dict[str, object]]
        Flattened tasks of every file below ``tasks`` and ``handlers``,
        whether or not ``main`` reaches it. Empty when the role has neither.
    """
    return [
        task
        for directory in ROLE_TASK_DIRECTORIES
        for path in sorted((role / directory).rglob("*"))
        if path.suffix in TASK_FILE_SUFFIXES
        for task in _flatten_tasks(_document(path), path)
    ]
