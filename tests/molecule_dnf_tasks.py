"""Recognize the tasks that run DNF on Rocky Linux.

:mod:`molecule_rocky10_bootstrap_contract` uses this to find the scenarios that
need the repository bootstrap. A task may name a module that resolves to DNF, or
run the program from a command line.
"""

import re
from pathlib import PurePath

# ``yum`` and ``package`` resolve to DNF on Rocky Linux.
_PREFIXES = ("ansible.builtin.", "ansible.legacy.", "")
DNF_MODULES = tuple(
    prefix + name for prefix in _PREFIXES for name in ("dnf", "dnf5", "yum", "package")
)
COMMAND_MODULES = tuple(prefix + "command" for prefix in _PREFIXES)
SHELL_MODULES = tuple(
    prefix + name for prefix in _PREFIXES for name in ("shell", "raw")
)
# The program's own name, and not a path or a package that contains it.
_DNF_PROGRAM = re.compile(
    r"(?<![\w./-])(?:(?:/usr)?/bin/)?(?:dnf|yum|microdnf)(?![\w./-])"
)
# Programs that run another one, which their arguments name.
_LAUNCHERS = frozenset({
    "bash",
    "env",
    "ionice",
    "nice",
    "nohup",
    "setsid",
    "sh",
    "stdbuf",
    "sudo",
    "timeout",
})


def _command_words(source: object) -> list[str]:
    """Return the words of a command given as a string, ``cmd`` or ``argv``.

    Returns
    -------
    list[str]
        The program, then its arguments; empty for anything else.
    """
    match source:
        case str():
            return source.split()
        case {"argv": [*words]}:
            return [str(word) for word in words]
        case {"cmd": command}:
            return str(command).split()
        case _:
            return []


def _command_runs_dnf(words: list[str]) -> bool:
    """Return whether a command without a shell runs a DNF program.

    Returns
    -------
    bool
        True when the program is one, or when a launcher or a templated
        program has an argument that names one. To any other program the name
        is only data, as in ``rpm -q dnf``.
    """
    if not words:
        return False
    runs_another = PurePath(words[0]).name in _LAUNCHERS or "{{" in words[0]
    program = words if runs_another else words[:1]
    return any(_DNF_PROGRAM.search(word) for word in program)


def _sources(task: dict[str, object], modules: tuple[str, ...]) -> list[list[str]]:
    """Return the words of each command that *task* gives one of *modules*.

    Returns
    -------
    list[list[str]]
        One entry for the module's own value and one for the task's ``args``.
    """
    return [
        _command_words(source)
        for module in modules
        if module in task
        for source in (task[module], task.get("args"))
    ]


def runs_dnf(task: dict[str, object]) -> bool:
    """Return whether *task* runs DNF on Rocky Linux.

    Parameters
    ----------
    task
        Leaf task mapping, with its module as a key.

    Returns
    -------
    bool
        True for any of :data:`DNF_MODULES`, for a command that runs the
        program, and for a shell line that names it anywhere, since that may
        hold several commands.
    """
    if any(module in task for module in DNF_MODULES):
        return True
    shells = [line for source in _sources(task, SHELL_MODULES) for line in source]
    commands = _sources(task, COMMAND_MODULES)
    return any(map(_DNF_PROGRAM.search, shells)) or any(
        map(_command_runs_dnf, commands)
    )
