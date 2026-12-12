"""Build the reviewed, fail-closed overlay of the CodeGraph engine role.

The overlay copies the role into a temporary roles directory and rewrites its
reachable task files so the behaviour tests observe fixture paths instead of
the controller's ``/etc`` and retired services. The reviewed unit-file stats
and the sudoers removal are redirected; every other action outside a small
no-host-effect allowlist becomes a fail-closed guard. Pinned tasks and include
targets are checked before any rewrite, and the rewritten file is scanned for
host-path literals.

The overlay is not an operating-system sandbox. It confines what these tests
ask Ansible to do, not what the Ansible process could do.
"""

from __future__ import annotations

import collections.abc as cabc
import shutil
import typing as typ

import yaml
from agent_tools_codegraph_engine_pins import (
    ENGINE_TASK_FILE,
    GUARD_MARKER,
    HOST_PATH_LITERALS,
    PINNED_TASKS,
    REVIEWED_INCLUDES,
    SAFE_ACTIONS,
    TASK_KEYWORDS,
    EngineFixtureError,
    _redirect_pinned_paths,
    _refuse_handler_files,
    _verify_pins,
)
from test_yaml_task_utils import iter_yaml_tasks, leaf_strings

if typ.TYPE_CHECKING:
    from pathlib import Path

ROLE_DIRECTORIES = (
    "tasks",
    "defaults",
    "vars",
    "meta",
    "files",
    "templates",
    "handlers",
)
_INCLUDE_ACTIONS = (
    "ansible.builtin.include_tasks",
    "include_tasks",
    "ansible.builtin.import_tasks",
    "import_tasks",
)
_NESTED_KEYS = ("block", "rescue", "always")
type FixtureRedirects = cabc.Mapping[str, str]


def build_engine_overlay(
    role_source: Path,
    roles_path: Path,
    *,
    redirects: FixtureRedirects,
) -> None:
    """Copy and rewrite the reviewed engine role task files.

    Parameters
    ----------
    role_source : Path
        Role directory to copy.
    roles_path : Path
        Destination roles directory for the ``agent_tools`` overlay.
    redirects : FixtureRedirects
        Fixture attribute name to absolute path for each redirected task.
    """
    for directory in ROLE_DIRECTORIES:
        source = role_source / directory
        if source.is_dir():
            shutil.copytree(source, roles_path / directory, dirs_exist_ok=True)
    _refuse_handler_files(roles_path)
    documents = {
        name: _load_task_file(roles_path / "tasks" / name)
        for name in _reachable_task_files(roles_path)
    }
    _verify_pins(documents)
    _redirect_pinned_paths(documents, redirects)
    _rewrite_documents(documents, roles_path)


def _load_task_file(path: Path) -> list[dict[str, object]]:
    """Load one task file as a list of task mappings.

    Returns
    -------
    list[dict[str, object]]
        The parsed tasks in file order.

    Raises
    ------
    EngineFixtureError
        If the file is not a YAML task list.
    """
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, list):
        message = f"{path} must contain a task list"
        raise EngineFixtureError(message)
    return typ.cast("list[dict[str, object]]", loaded)


def _include_targets(tasks: list[dict[str, object]]) -> list[str]:
    """Return every include or import target named by *tasks*.

    Returns
    -------
    list[str]
        Target file names in document order.
    """
    return [
        target
        for task in iter_yaml_tasks(tasks)
        for action in _INCLUDE_ACTIONS
        if action in task
        for target in _include_action_targets(task, action)
    ]


def _include_action_targets(
    task: dict[str, object],
    action: str,
) -> list[str]:
    """Return the targets one include action names, or refuse the task.

    Returns
    -------
    list[str]
        The targets named by the module value and task-level ``args``.

    Raises
    ------
    EngineFixtureError
        If the include task names no target at all.
    """
    value = task[action]
    if isinstance(value, str):
        return [value]
    named = _named_targets(task, value)
    if not named:
        message = f"include task {task.get('name')!r} names no target"
        raise EngineFixtureError(message)
    return named


def _named_targets(
    task: dict[str, object],
    value: object,
) -> list[str]:
    """Return targets named by the module value and task-level ``args``.

    Returns
    -------
    list[str]
        Every ``file`` or ``_raw_params`` value found in either mapping.
    """
    mappings = [
        typ.cast("dict[str, object]", candidate)
        for candidate in (value, task.get("args"))
        if isinstance(candidate, dict)
    ]
    return [
        target
        for mapping in mappings
        for key in ("file", "_raw_params")
        if isinstance(target := mapping.get(key), str)
    ]


def _reachable_task_files(roles_path: Path) -> list[str]:
    """Walk the engine entry point's includes, refusing unreviewed targets.

    Returns
    -------
    list[str]
        The entry point and every reviewed include it reaches.
    """
    tasks_directory = roles_path / "tasks"
    reachable = [ENGINE_TASK_FILE]
    index = 0
    while index < len(reachable):
        name = reachable[index]
        index += 1
        for target in _include_targets(_load_task_file(tasks_directory / name)):
            _require_reviewed_include(target, name)
            if target not in reachable:
                reachable.append(target)
    _require_reviewed_reach(reachable)
    return reachable


def _require_reviewed_include(target: str, name: str) -> None:
    """Refuse an include target outside the reviewed set.

    Raises
    ------
    EngineFixtureError
        If *target* is not a reviewed include file.
    """
    if target not in REVIEWED_INCLUDES:
        message = f"unreviewed include target {target!r} in {name}"
        raise EngineFixtureError(message)


def _require_reviewed_reach(reachable: list[str]) -> None:
    """Refuse a reachable set that differs from the reviewed includes.

    Raises
    ------
    EngineFixtureError
        If the walked set is not exactly the entry point and both reviews.
    """
    if set(reachable) - {ENGINE_TASK_FILE} != set(REVIEWED_INCLUDES):
        message = (
            "the engine entry point's reviewed includes changed: "
            f"reached {sorted(reachable)}"
        )
        raise EngineFixtureError(message)


def _action_key(task: dict[str, object]) -> str | None:
    """Return the task's action key, whether prefixed or bare.

    Returns
    -------
    str | None
        The first key that is not a task keyword, or ``None`` for a block.
    """
    return next(
        (
            key
            for key in task
            if key not in TASK_KEYWORDS and not key.startswith("with_")
        ),
        None,
    )


def _guard_task(
    task: dict[str, object],
    name: str,
    task_file: str,
) -> dict[str, object]:
    """Replace one action outside the allowlist with a fail-closed guard.

    Returns
    -------
    dict[str, object]
        A fail task that keeps the original name and conditions.
    """
    guarded: dict[str, object] = {
        "name": name,
        "ansible.builtin.fail": {
            "msg": (
                f"{GUARD_MARKER}{task_file} task {name!r} would touch host "
                "state the CodeGraph engine fixture does not model"
            )
        },
    }
    if "when" in task:
        guarded["when"] = task["when"]
    return guarded


def _guard_tasks(
    tasks: list[dict[str, object]],
    task_file: str,
) -> None:
    """Guard every action outside the allowlist except the pinned reviews."""
    pinned_names = {pin.name for pin in PINNED_TASKS if pin.task_file == task_file}
    for index, task in enumerate(tasks):
        if task.get("name") in pinned_names:
            continue
        if _is_block(task):
            _guard_block(task, task_file)
        else:
            _guard_action(tasks, index, task, task_file)


def _is_block(task: dict[str, object]) -> bool:
    """Return whether *task* wraps nested task lists.

    Returns
    -------
    bool
        Whether the task declares a ``block`` list.
    """
    return isinstance(task.get("block"), list)


def _guard_block(task: dict[str, object], task_file: str) -> None:
    """Guard every child of one block wrapper."""
    for key in _NESTED_KEYS:
        children = task.get(key)
        if isinstance(children, list):
            _guard_tasks(typ.cast("list[dict[str, object]]", children), task_file)


def _guard_action(
    tasks: list[dict[str, object]],
    index: int,
    task: dict[str, object],
    task_file: str,
) -> None:
    """Replace one task's action with a guard when it is not allowlisted."""
    action = _action_key(task)
    if action is not None and action not in SAFE_ACTIONS:
        name = str(task.get("name", ""))
        tasks[index] = _guard_task(task, name, task_file)


def _is_guard(task: dict[str, object]) -> bool:
    """Return whether *task* is this module's fail-closed guard.

    Returns
    -------
    bool
        Whether the task is a generated guard rather than role behaviour.
    """
    action = task.get("ansible.builtin.fail")
    return isinstance(action, dict) and str(action.get("msg", "")).startswith(
        GUARD_MARKER
    )


def _scan_for_host_paths(
    tasks: list[dict[str, object]],
    task_file: str,
) -> None:
    """Refuse a host-path literal left in a task that is not a guard.

    Raises
    ------
    EngineFixtureError
        If an unguarded task names a path outside the fixture.
    """
    pinned_names = {pin.name for pin in PINNED_TASKS if pin.task_file == task_file}
    for task in iter_yaml_tasks(tasks):
        if task.get("name") in pinned_names or _is_guard(task):
            continue
        found = _first_host_path(task)
        if found is not None:
            message = (
                f"{task_file} task {task.get('name')!r} names host path "
                f"{found!r} outside the fixture boundary"
            )
            raise EngineFixtureError(message)


def _first_host_path(task: dict[str, object]) -> str | None:
    """Return the first host-path literal found anywhere in *task*.

    Returns
    -------
    str | None
        The matched literal, or ``None`` when the task names no host path.
    """
    for value in leaf_strings(task):
        found = next(
            (literal for literal in HOST_PATH_LITERALS if literal in value),
            None,
        )
        if found is not None:
            return found
    return None


def _rewrite_documents(
    documents: dict[str, list[dict[str, object]]],
    roles_path: Path,
) -> None:
    """Guard, scan and write every reachable task document."""
    for name, tasks in documents.items():
        _guard_tasks(tasks, name)
        _scan_for_host_paths(tasks, name)
        _write_task_file(roles_path / "tasks" / name, tasks)


def _write_task_file(path: Path, tasks: list[dict[str, object]]) -> None:
    """Write one rewritten task document."""
    path.write_text(
        yaml.safe_dump(tasks, sort_keys=False, width=4096),
        encoding="utf-8",
    )
