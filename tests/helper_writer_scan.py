"""Read the roles' task files for what they write.

The files are read, not run, so this reaches writers that no test executes. It
reads the ``copy``, ``template``, ``get_url``, ``file`` and ``unarchive`` tasks;
a command that installs something is outside its reach.
"""

from __future__ import annotations

import collections
import dataclasses
import posixpath
import re
import typing as typ
from pathlib import PurePosixPath

import yaml
from helper_writer_paths import ANY, EXPRESSION, could_reach_helpers, mask
from test_yaml_task_utils import load_yaml_tasks

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

_WRITERS = ("copy", "template", "get_url", "file", "unarchive")
_REFERENCE = re.compile(
    r"\{\{\s*(?P<name>[A-Za-z_][\w.]*)\s*(?P<filter>\|\s*dirname\s*)?\}\}"
)
# The home directory, however the role spells it. An expression that does more
# than name it may give something else, and is left unsettled.
_HOME = re.compile(
    r"\{\{\s*(?:ansible_user_dir|ansible_(?:env|facts)(?:\.env)?"
    r"(?:\.(?:HOME|user_dir)|\[['\"](?:HOME|user_dir)['\"]\])"
    r"|\(ansible_env \| default\(\{\}\)\)\.get\('HOME', ''\))"
    r"(?:\s*\|\s*default\(\s*['\"]~['\"]\s*\))?\s*\}\}"
)


@dataclasses.dataclass(slots=True)
class Scan:
    """What the task files under one collections directory write."""

    modes: dict[str, set[tuple[str, str]]] = dataclasses.field(
        default_factory=lambda: collections.defaultdict(set)
    )
    unresolved: set[tuple[str, str]] = dataclasses.field(default_factory=set)

    def conflicts(self) -> dict[str, set[tuple[str, str]]]:
        """Return the names whose writers do not agree on a mode.

        Returns
        -------
        dict[str, set[tuple[str, str]]]
            Each such name with its roles and modes.
        """
        return {
            name: writers
            for name, writers in self.modes.items()
            if len({mode for _, mode in writers}) > 1
        }


def _load_variables(role: Path) -> dict[str, object]:
    """Return the role's defaults and vars.

    Parameters
    ----------
    role : Path
        The role directory.

    Returns
    -------
    dict[str, object]
        Each variable, and each key of a mapping as ``name.key``.
    """
    variables: dict[str, object] = {}
    for directory in ("defaults", "vars"):
        for path in sorted((role / directory).rglob("*.yml")):
            variables.update(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    for name, value in list(variables.items()):
        if isinstance(value, dict):
            variables |= {f"{name}.{key}": entry for key, entry in value.items()}
    return variables


def _walk(tasks: list[dict[str, object]]) -> cabc.Iterator[dict[str, object]]:
    """Yield every task, including those in ``block``, ``rescue`` and ``always``.

    Parameters
    ----------
    tasks : list[dict[str, object]]
        The tasks as written.

    Yields
    ------
    dict[str, object]
        Each task.
    """
    for task in tasks:
        yield task
        for section in ("block", "rescue", "always"):
            yield from _walk(typ.cast("list[dict[str, object]]", task.get(section, [])))


def expand(
    text: str,
    variables: cabc.Mapping[str, object],
    seen: frozenset[str] = frozenset(),
) -> str:
    """Substitute the ``{{ name }}`` references that ``variables`` settle.

    A referenced value is expanded in full before a filter sees it, and a
    filtered value that is still not settled is left alone.

    Parameters
    ----------
    text : str
        What a task or a variable says.
    variables : collections.abc.Mapping[str, object]
        What each name stands for.
    seen : frozenset[str]
        The names being expanded, so that a cycle ends.

    Returns
    -------
    str
        The text, with every unsettled reference left as written.
    """

    def value(expression: re.Match[str]) -> str:
        """Return the replacement for one expression, or the expression itself.

        Returns
        -------
        str
            The settled value.
        """
        if _HOME.fullmatch(expression[0]):
            return "~"
        match = _REFERENCE.fullmatch(expression[0])
        if match is None:
            return expression[0]
        name = match["name"]
        found = variables.get(name)
        if not isinstance(found, str) or name in seen:
            return match[0]
        settled = expand(found, variables, seen | {name})
        if not match["filter"]:
            return settled
        return match[0] if "{{" in settled else posixpath.dirname(settled)

    return EXPRESSION.sub(value, text)


def loop_scopes(
    task: dict[str, object], variables: dict[str, object]
) -> list[dict[str, object]]:
    """Return the variables of each pass of a task, as far as they are written.

    Parameters
    ----------
    task : dict[str, object]
        One task.
    variables : dict[str, object]
        What the role's defaults, vars and temporaries settle.

    Returns
    -------
    list[dict[str, object]]
        One mapping for each pass.
    """
    loop = task.get("loop", task.get("with_items"))
    if isinstance(loop, str) and (match := _REFERENCE.fullmatch(loop)):
        loop = variables.get(match["name"])
    if not isinstance(loop, list):
        return [variables]
    control = typ.cast("dict[str, str]", task.get("loop_control", {}))
    variable = control.get("loop_var", "item")
    scopes = []
    for item in loop:
        scope = {**variables, variable: item}
        if isinstance(item, dict):
            scope |= {f"{variable}.{key}": value for key, value in item.items()}
        scopes.append(scope)
    return scopes


def _writes(task: dict[str, object]) -> tuple[str, dict[str, object]] | None:
    """Return the destination and arguments of a task that writes a file.

    Only ``copy`` and ``template`` name a file after their ``src``.

    Parameters
    ----------
    task : dict[str, object]
        One task.

    Returns
    -------
    tuple[str, dict[str, object]] | None
        The destination as written and the arguments, or ``None``.
    """
    for module in _WRITERS:
        arguments = task.get(f"ansible.builtin.{module}", task.get(module))
        if not isinstance(arguments, dict):
            continue
        written = str(arguments.get("path", arguments.get("dest", "")))
        if module in {"copy", "template"}:
            return written, arguments
        unnamed = arguments | {"src": None}
        if module == "unarchive":
            # A directory destination: the archive holds the names.
            return written, unnamed | {"archive": True}
        if module == "get_url":
            return written, unnamed
        # A directory or link has no helper mode of its own.
        if arguments.get("state", "file") in {"file", "touch"} and "mode" in arguments:
            return written, unnamed
    return None


def _helper_name(destination: str, source: object) -> str | None:
    """Return the ``~/.local/bin`` name an expanded destination writes.

    Doubled separators and ``.`` parts are dropped before comparing. ``..`` is
    kept as written, so two spellings that differ by it are not matched.

    Parameters
    ----------
    destination : str
        The destination, expanded.
    source : object
        The ``src`` that names a file in a directory, if the module has one.

    Returns
    -------
    str | None
        The name, an empty string for a destination elsewhere, or ``None`` when it
        cannot be told.
    """
    masked = mask(destination)
    # A trailing separator marks a directory destination, so it is kept.
    slash = "/" if masked.endswith("/") else ""
    masked = f"{PurePosixPath(masked)}{slash}"
    if masked.endswith("/.local/bin"):
        masked += "/"
    head, found, name = masked.partition("/.local/bin/")
    if not found:
        return None if ANY in masked and could_reach_helpers(masked) else ""
    # What leads up to the directory is unknown altogether.
    if masked.startswith((ANY, f"~/{ANY}", f"~/.local/{ANY}")):
        return None
    # Only a home holds helpers: not a temporary directory, nor ``/etc``.
    if not could_reach_helpers(f"{head}/.local/bin/"):
        return ""
    name = mask(name or str(source or "").rsplit("/", 1)[-1])
    return None if not name or ANY in name else name


def _temporaries(role: Path, tasks: list[dict[str, object]]) -> dict[str, str]:
    """Give each temporary directory a role registers a path of its own.

    The scan does not follow the order of a run, so a name registered twice in
    one role is left unsettled, and what is written under it is reported.

    Parameters
    ----------
    role : Path
        The role directory.
    tasks : list[dict[str, object]]
        The tasks as written.

    Returns
    -------
    dict[str, str]
        The ``.path`` of each name registered once.
    """
    made = [
        (index, str(task["register"]))
        for index, task in enumerate(tasks)
        if "register" in task
        and ("ansible.builtin.tempfile" in task or "tempfile" in task)
    ]
    times = collections.Counter(name for _, name in made)
    collection = role.parent.parent.name
    return {
        f"{name}.path": f"<temporary:{collection}.{role.name}:{index}>"
        for index, name in made
        if times[name] == 1
    }


def role_context(role: Path) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Return every task of the role and the variables that settle names.

    Parameters
    ----------
    role : Path
        The role directory.

    Returns
    -------
    tuple[list[dict[str, object]], dict[str, object]]
        The tasks and handlers, and the variables.
    """
    files = [*(role / "tasks").rglob("*.yml"), *(role / "handlers").rglob("*.yml")]
    tasks = [task for path in sorted(files) for task in _walk(load_yaml_tasks(path))]
    variables = _load_variables(role)
    # A temporary directory the role makes is not ``~/.local/bin``.
    variables |= _temporaries(role, tasks)
    return tasks, variables


def _writing_tasks(
    tasks: list[dict[str, object]],
) -> cabc.Iterator[tuple[dict[str, object], tuple[str, dict[str, object]]]]:
    """Yield each task that writes a file, with what it writes.

    Parameters
    ----------
    tasks : list[dict[str, object]]
        The tasks as written.

    Yields
    ------
    tuple[dict[str, object], tuple[str, dict[str, object]]]
        The task, its destination and arguments.
    """
    for task in tasks:
        if (write := _writes(task)) is not None:
            yield task, write


def _scan_role(role: Path, found: Scan) -> None:
    """Add the writers in one role's tasks and handlers to ``found``.

    Parameters
    ----------
    role : Path
        The role directory.
    found : Scan
        The scan so far.
    """
    tasks, variables = role_context(role)
    for task, (written, arguments) in _writing_tasks(tasks):
        for scope in loop_scopes(task, variables):
            name = _helper_name(expand(written, scope), arguments.get("src"))
            if name and arguments.get("archive"):
                name = None
            if name is None:
                found.unresolved.add((role.name, written))
            elif name:
                mode = expand(str(arguments.get("mode")), scope)
                found.modes[name].add((role.name, mode))


def scan(root: Path) -> Scan:
    """Scan every role under ``root`` for writers of ``~/.local/bin`` names.

    Parameters
    ----------
    root : Path
        A collections directory.

    Returns
    -------
    Scan
        What the roles write.
    """
    found = Scan()
    for role in sorted(root.glob("*/roles/*")):
        _scan_role(role, found)
    return found
