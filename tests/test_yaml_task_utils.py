"""Shared test utilities for inspecting Ansible task YAML.

This module is the single import point for tests that need to load and
search Ansible role task files without relying on raw string matching.

Public API
----------
load_yaml_mapping(path)
    Load a YAML file that contains a top-level mapping.  Raises
    ``AssertionError`` with test-oriented context on I/O or parse errors.

load_yaml_tasks(path)
    Load an Ansible task file as a structured list of task mappings.
    Raises ``AssertionError`` with test-oriented context on I/O, parse,
    or schema errors.

play_tasks(path)
    Load a Molecule playbook and return its tasks, tolerating a file that is
    already a bare task list.  Molecule prepares and verifies are playbooks
    while some scenario fragments are bare lists, so callers that must reach
    one named task do not have to know which shape they were handed.

find_yaml_task(tasks, task_name)
    Return the first task whose ``name`` key equals *task_name*, searching
    recursively into ``block``, ``rescue``, and ``always`` sub-lists.
    Raises ``AssertionError`` with a descriptive message when the task is
    not found.

iter_yaml_tasks(tasks)
    Generator that yields every task in a parsed Ansible task list,
    recursing depth-first into ``block``, ``rescue``, and ``always``
    sub-lists.  Use it to sweep a task file for every task that has some
    property rather than reaching one task by name.

task_module(task, module)
    Return *task*'s argument mapping for *module*, asserting that the task
    uses that module.  Shared by the role-contract tests so the mapping
    access stays type-checked and consistently diagnosed.

task_module_str(task, module, key)
    Return a string argument nested under *task*'s *module* mapping at
    *key*, asserting the module is used and the value is text.  Replaces
    the double-cast idiom used to reach ``content``-style string fields.

task_fires(task, variables)
    Return whether every ``when`` clause of *task* holds for *variables*,
    treating a single-string ``when`` as one clause.  Evaluates with
    ``StrictUndefined`` and the Ansible ``bool`` and ``regex_replace``
    filters, so a variable the caller forgets to supply fails the test.

The Weave driver renderer lives in ``weave_driver_command``: it is specific to
that role's variables, while this module is the generic task-file entry point.
Identifying which module a task invokes lives in ``yaml_task_modules``, which
keeps that question in one place without growing this module's line budget.

Private helpers
---------------
_iter_task_sub_lists(task)
    Generator that yields tasks from the ``block``, ``rescue``, and
    ``always`` sub-lists of a single task.  Separates per-key traversal
    from the outer loop in ``iter_yaml_tasks`` to keep nesting depth
    within CodeScene thresholds.

_search_yaml_tasks(tasks, task_name)
    Return the first task whose ``name`` equals *task_name*, or ``None``
    on a miss.  Delegates traversal to ``iter_yaml_tasks``.
"""

import collections.abc as cabc
import re
import typing as typ
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined

type YamlTask = dict[str, object]


def load_yaml_mapping(path: Path) -> dict[str, object]:
    """Load a YAML file expected to contain a top-level mapping."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{path} must contain a YAML mapping"
    return typ.cast("dict[str, object]", data)


def load_yaml_tasks(path: Path) -> list[YamlTask]:
    """Load an Ansible task file as structured YAML."""
    try:
        tasks = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        msg = f"expected task file {path} to be readable"
        raise AssertionError(msg) from exc
    except yaml.YAMLError as exc:
        msg = f"expected task file {path} to contain valid YAML"
        raise AssertionError(msg) from exc

    assert isinstance(tasks, list), f"{path} must contain a YAML task list"
    assert all(isinstance(task, dict) for task in tasks), (
        f"{path} must contain a list of mapping entries"
    )
    return typ.cast("list[YamlTask]", tasks)


def play_tasks(path: Path) -> list[YamlTask]:
    """Return a playbook's tasks, tolerating an already bare task list.

    Parameters
    ----------
    path : Path
        The YAML file to read. A playbook's single play contributes its
        ``tasks`` list; a bare task list is returned unchanged.

    Returns
    -------
    list[YamlTask]
        The tasks declared by *path*.

    Raises
    ------
    AssertionError
        If the file is empty, or a play declares no task list.
    """
    loaded = load_yaml_tasks(path)
    assert loaded, f"{path} must contain at least one task"
    first = loaded[0]
    if isinstance(first, dict) and "tasks" in first:
        tasks = first["tasks"]
        assert isinstance(tasks, list), f"{path} must declare a task list"
        return typ.cast("list[YamlTask]", tasks)
    return loaded


def _validate_nested_tasks(nested_key: str, nested_tasks: list[object]) -> None:
    """Assert every entry in a nested task list is a mapping."""
    for item in nested_tasks:
        assert isinstance(item, dict), (
            f"{nested_key!r} must contain task mappings; found {item!r}"
        )


def _iter_task_sub_lists(task: YamlTask) -> cabc.Iterator[YamlTask]:
    """Yield tasks nested under block/rescue/always keys of a single task."""
    for nested_key in ("block", "rescue", "always"):
        nested_tasks = task.get(nested_key)
        if isinstance(nested_tasks, list):
            _validate_nested_tasks(nested_key, typ.cast("list[object]", nested_tasks))
            yield from iter_yaml_tasks(typ.cast("list[YamlTask]", nested_tasks))


def iter_yaml_tasks(tasks: list[YamlTask]) -> cabc.Iterator[YamlTask]:
    """Yield every task in a parsed Ansible task list.

    Parameters
    ----------
    tasks : list[YamlTask]
        Top-level task mappings from a parsed Ansible task file.

    Yields
    ------
    YamlTask
        Each top-level task and each task nested below its ``block``,
        ``rescue``, or ``always`` keys.

    Raises
    ------
    AssertionError
        If a recognised nested task list contains an entry that is not a
        mapping. Non-list values for nested-task keys are ignored.

    Notes
    -----
    Traversal is depth-first and pre-order: a containing task is yielded
    before its nested tasks. Nested sections are visited in ``block``,
    ``rescue``, then ``always`` order, and the same traversal applies
    recursively at every depth.
    """
    for task in tasks:
        yield task
        yield from _iter_task_sub_lists(task)


def _search_yaml_tasks(tasks: list[YamlTask], task_name: str) -> YamlTask | None:
    """Search a parsed Ansible task list recursively, returning None on miss."""
    return next(
        (t for t in iter_yaml_tasks(tasks) if t.get("name") == task_name),
        None,
    )


def find_yaml_task(tasks: list[YamlTask], task_name: str) -> YamlTask:
    """Return the named task from a parsed Ansible task list."""
    found = _search_yaml_tasks(tasks, task_name)
    assert found is not None, f"expected task {task_name!r} to exist"
    return found


def task_module(task: YamlTask, module: str) -> dict[str, object]:
    """Return a task's argument mapping for *module*, asserting it is used.

    Parameters
    ----------
    task : YamlTask
        The parsed Ansible task mapping to inspect.
    module : str
        The module key to look up within the task, for example
        ``"ansible.builtin.copy"``.

    Returns
    -------
    dict[str, object]
        The argument mapping stored under ``task[module]``.

    Raises
    ------
    AssertionError
        If the task has no ``module`` entry, or that entry is not a mapping.
    """
    config = task.get(module)
    assert isinstance(config, dict), f"task {task.get('name')!r} must use {module}"
    return typ.cast("dict[str, object]", config)


# Ansible supplies the `bool` filter; Jinja has no such filter, and Ansible
# reads "false", "no", "off" and "0" as false where the built-in `bool()` would
# return True. A role test that passes `-e flag=false` supplies that string, so
# the stand-in has to agree with Ansible or the test would judge a clause the
# role evaluates differently.
#
# The accepted spellings are deliberately narrower than
# `ansible.module_utils.parsing.convert_bool.BOOLEANS_TRUE`, which also lists
# "y" and "t". The `bool` *filter* does not consult that set: ansible-core
# 2.18.6 and 2.20.5 both coerce "y" and "t" to False, and 2.20.5 emits a
# deprecation warning for doing so. That set governs playbook keywords such as
# `become`, not this filter, so mirroring it here would let a test judge a
# clause the role evaluates the other way.
_WHEN_TRUE_STRINGS = frozenset({"1", "on", "true", "yes"})


def _ansible_bool(value: object) -> bool:
    """Mirror Ansible's ``bool`` filter for the values a play can pass."""
    match value:
        case bool() as flag:
            return flag
        case _:
            return str(value).strip().lower() in _WHEN_TRUE_STRINGS


def _ansible_regex_replace(value: object, pattern: str, replacement: str) -> str:
    """Mirror Ansible's ``regex_replace`` filter for a ``when`` clause."""
    return re.sub(pattern, replacement, str(value))


_WHEN_ENVIRONMENT = Environment(undefined=StrictUndefined, autoescape=True)
_WHEN_ENVIRONMENT.filters["bool"] = _ansible_bool
# `regex_replace` is Ansible's, not Jinja's, and the storage migration's
# refusal clause strips an `rsync --itemize-changes` prefix with it.
_WHEN_ENVIRONMENT.filters["regex_replace"] = _ansible_regex_replace


def task_fires(task: YamlTask, variables: cabc.Mapping[str, object]) -> bool:
    """Return whether every ``when`` clause of *task* holds for *variables*.

    Parameters
    ----------
    task : YamlTask
        The parsed Ansible task mapping whose ``when`` is evaluated.  A task
        without ``when`` always fires, and a single string is one clause.
    variables : Mapping[str, object]
        The variables the clauses may reference.

    Returns
    -------
    bool
        ``True`` when every clause evaluates truthy.

    Raises
    ------
    AssertionError
        If ``when`` has a shape Ansible does not accept, such as a mapping.
        The message names the task so the offending YAML is easy to find.

    Examples
    --------
    >>> task_fires({"name": "t", "when": "flag | bool"}, {"flag": True})
    True
    >>> task_fires({"name": "t", "when": "flag | bool"}, {"flag": "false"})
    False
    >>> task_fires({"name": "t", "when": "flag | bool"}, {"flag": "y"})
    False
    >>> task_fires({"name": "t", "when": "flag | bool"}, {"flag": "yes"})
    True
    >>> task_fires({"name": "t", "when": True}, {})
    True
    >>> task_fires({"name": "t", "when": ["a", "b"]}, {"a": 1, "b": 0})
    False
    >>> task_fires({"name": "t", "when": {"a": 1}}, {})
    Traceback (most recent call last):
        ...
    AssertionError: task 't' has an unsupported when: {'a': 1}
    """
    # Ansible accepts a single clause, a YAML boolean, or a list of either.
    match task.get("when", []):
        case str() as clause:
            clauses = [clause]
        case bool() as flag:
            clauses = [str(flag)]
        case list() as listed:
            clauses = [str(clause) for clause in listed]
        case other:
            msg = f"task {task.get('name')!r} has an unsupported when: {other!r}"
            raise AssertionError(msg)
    # ``undefined_to_none=False`` keeps a bare undefined name raising instead
    # of collapsing to a falsy ``None``, which would silently pass a test that
    # asserts a task is skipped.
    return all(
        _WHEN_ENVIRONMENT.compile_expression(clause, undefined_to_none=False)(
            **variables
        )
        for clause in clauses
    )


def task_module_str(task: YamlTask, module: str, key: str) -> str:
    """Return a string argument nested under *task*'s *module* mapping.

    Parameters
    ----------
    task : YamlTask
        The parsed Ansible task mapping to inspect.
    module : str
        The module key to look up within the task, for example
        ``"ansible.builtin.copy"``.
    key : str
        The argument name within the module's mapping, for example
        ``"content"``.

    Returns
    -------
    str
        The value stored at ``task[module][key]``.

    Raises
    ------
    AssertionError
        If the task has no ``module`` entry, that entry is not a mapping,
        or the value at *key* is not a string.
    """
    config = task_module(task, module)
    value = config.get(key)
    assert isinstance(value, str), (
        f"task {task.get('name')!r} {module}.{key} must be a string"
    )
    return value


def leaf_strings(value: object) -> list[str]:
    """Return every string anywhere inside *value*.

    Parameters
    ----------
    value : object
        Parsed YAML value of any shape.

    Returns
    -------
    list[str]
        Every string found at any depth, in document order.
    """
    match value:
        case str():
            return [value]
        case dict():
            return [leaf for item in value.values() for leaf in leaf_strings(item)]
        case list():
            return [leaf for item in value for leaf in leaf_strings(item)]
        case _:
            return []
