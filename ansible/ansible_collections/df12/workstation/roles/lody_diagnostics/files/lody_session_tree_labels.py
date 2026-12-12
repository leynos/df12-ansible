"""Label a process by its interpreter entry point for ``lody-session-tree``.

Labels deliberately stop at the entry point. A process's remaining arguments
can carry prompts, paths and credentials, so the report names the interpreter
and, at most, the script or module it runs.
"""

import collections.abc as cabc
import contextlib
import dataclasses
import os
import re
from pathlib import Path

import lody_session_tree_procs as procs

GENERIC_ENTRY_POINTS = frozenset({
    "server.mjs",
    "server.js",
    "index.js",
    "index.mjs",
    "main.py",
    "__main__.py",
})
PYTHON_OPTIONS = frozenset({
    "-W",
    "-X",
    "-r",
    "--require",
    "--import",
    "--loader",
    "--experimental-loader",
    "--conditions",
    "--check-hash-based-pycs",
})
NODE_INLINE = r"-[^-]*[ep].*|--(?:eval|print)(?:=.*)?"
NODE_OPTIONS = frozenset({
    "-r",
    "--require",
    "--import",
    "--loader",
    "--experimental-loader",
    "--conditions",
})
MODULE_NAME = re.compile(r"[\w.]+")


@dataclasses.dataclass(frozen=True, slots=True)
class _Runtime:
    """How one interpreter family spells inline code and a module entry point."""

    inline: re.Pattern[str]
    module_flag: str | None
    valued_options: frozenset[str]


@dataclasses.dataclass(frozen=True, slots=True)
class _ModuleEntry:
    """A ``-m`` entry point, which names a module rather than a script file."""

    module: str


# Each pattern matches an interpreter executable name, so a label can apply the
# right inline-code and module-flag rules to that family's arguments.
RUNTIMES = (
    (
        re.compile(r"python(?:\d+(?:\.\d+)*)?"),
        _Runtime(re.compile(r"-[^-]*c.*"), "-m", PYTHON_OPTIONS),
    ),
    (
        re.compile(r"node(?:-?\d+)?"),
        _Runtime(re.compile(NODE_INLINE), None, NODE_OPTIONS),
    ),
)


def printable(text: str) -> str:
    """Replace non-printable characters so terminal output stays intact.

    Parameters
    ----------
    text : str
        Text that may carry control characters from an untrusted process name.

    Returns
    -------
    str
        The same text with each non-printable character escaped.
    """
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def process_label(process: procs.Process) -> str:
    """Show an interpreter entry point, never its application arguments.

    Parameters
    ----------
    process : procs.Process
        One snapshot row, whose arguments are inspected but not reported.

    Returns
    -------
    str
        A printable label naming the process and, at most, its entry point.
    """
    name = printable(process.name)
    runtime = _runtime(process)
    if runtime is None:
        return name
    return _entry_label(name, process.pid, runtime, iter(process.argv[1:]))


def _runtime(process: procs.Process) -> _Runtime | None:
    """Select the interpreter family that owns this executable name.

    Parameters
    ----------
    process : procs.Process
        Row whose first argument names the executed interpreter.

    Returns
    -------
    _Runtime | None
        The matching runtime rules, or ``None`` for any other program.
    """
    if not process.argv:
        return None
    executable = Path(process.argv[0]).name
    for pattern, runtime in RUNTIMES:
        if pattern.fullmatch(executable):
            return runtime
    return None


def _entry_label(
    name: str,
    pid: int,
    runtime: _Runtime,
    arguments: cabc.Iterator[str],
) -> str:
    """Render the first positional argument as a visible entry point.

    Parameters
    ----------
    name : str
        Sanitised process name used as the label prefix.
    pid : int
        Process identifier, used to resolve a relative script path.
    runtime : _Runtime
        Interpretation rules for the process's interpreter family.
    arguments : Iterator[str]
        The process arguments that follow the interpreter executable.

    Returns
    -------
    str
        The rendered label, or the bare name when nothing identifies a script.
    """
    for entry in _positionals(arguments, runtime):
        if isinstance(entry, _ModuleEntry):
            return _module_label(name, entry.module)
        if entry == "-":
            return f"{name} (stdin)"
        if runtime.inline.fullmatch(entry):
            return f"{name} (inline code)"
        return f"{name} {printable(_entry_point(pid, entry))}"
    return name


def _positionals(
    arguments: cabc.Iterator[str],
    runtime: _Runtime,
) -> cabc.Iterator[str | _ModuleEntry]:
    """Yield the arguments that identify a script, dropping interpreter options.

    Parameters
    ----------
    arguments : Iterator[str]
        The process arguments that follow the interpreter executable.
    runtime : _Runtime
        Interpretation rules for the process's interpreter family.

    Yields
    ------
    str | _ModuleEntry
        Positional arguments in order, with a ``-m`` module as its own record.
    """
    options = iter(arguments)
    for argument in options:
        if not argument:
            continue
        if _terminal(argument, runtime):
            yield _terminal_value(argument, runtime, options)
            return
        if argument in runtime.valued_options:
            next(options, None)
            continue
        if argument == "--":
            yield from _terminated(options)
            return
        if argument.startswith("-"):
            continue
        yield argument
        return


def _terminal(argument: str, runtime: _Runtime) -> bool:
    """Report whether this argument ends the interpreter-option scan.

    Parameters
    ----------
    argument : str
        One argument from the process's vector.
    runtime : _Runtime
        Interpretation rules for the process's interpreter family.

    Returns
    -------
    bool
        Whether the argument is stdin, inline code, or a module flag.
    """
    if argument == "-" or runtime.inline.fullmatch(argument):
        return True
    return _module_argument(argument, runtime) is not None


def _terminal_value(
    argument: str,
    runtime: _Runtime,
    options: cabc.Iterator[str],
) -> str | _ModuleEntry:
    """Return the entry a terminal argument names, consuming a module name.

    Parameters
    ----------
    argument : str
        The terminal argument that ended the option scan.
    runtime : _Runtime
        Interpretation rules for the process's interpreter family.
    options : Iterator[str]
        The remaining arguments, read when the flag takes a module name.

    Returns
    -------
    str | _ModuleEntry
        Marker text for stdin or inline code, or the requested module.
    """
    module = _module_argument(argument, runtime)
    if module is not None:
        return _ModuleEntry(module or next(options, ""))
    return argument


def _module_argument(argument: str, runtime: _Runtime) -> str | None:
    """Return the module a ``-m`` argument names, attached or separate.

    Parameters
    ----------
    argument : str
        One argument from the process's vector.
    runtime : _Runtime
        Interpretation rules for the process's interpreter family.

    Returns
    -------
    str | None
        The attached module name, an empty string when the next argument names
        it, or ``None`` when the argument is not a module flag.
    """
    flag = runtime.module_flag
    if flag is None:
        return None
    if argument == flag:
        return ""
    if argument.startswith(flag) and not argument.startswith("--"):
        return argument[len(flag) :]
    return None


def _terminated(options: cabc.Iterator[str]) -> cabc.Iterator[str]:
    """Yield the single argument that follows an explicit ``--`` separator.

    Parameters
    ----------
    options : Iterator[str]
        The remaining arguments after ``--``.

    Yields
    ------
    str
        The next argument, when it is present and non-empty.
    """
    script = next(options, "")
    if script:
        yield script


def _module_label(name: str, module: str) -> str:
    """Name a ``-m`` module only when it is a plain dotted identifier.

    Parameters
    ----------
    name : str
        Sanitised process name used as the label prefix.
    module : str
        Module name as written on the command line.

    Returns
    -------
    str
        The module label, or the bare name for anything else.
    """
    if MODULE_NAME.fullmatch(module):
        return f"{name} -m {module}"
    return name


def _entry_point(pid: int, argument: str) -> str:
    """Resolve one positional argument to its visible entry-point label.

    Parameters
    ----------
    pid : int
        Process identifier, used to resolve a relative script path.
    argument : str
        Positional argument naming the script.

    Returns
    -------
    str
        A file name, or the last path components for a generic entry point.
    """
    script = _resolve_script(pid, argument)
    if script.name in GENERIC_ENTRY_POINTS:
        return str(Path(*script.parts[-4:]))
    return script.name


def _resolve_script(pid: int, argument: str) -> Path:
    """Resolve a script argument against the process's working directory.

    Parameters
    ----------
    pid : int
        Process identifier whose working directory anchors a relative path.
    argument : str
        Positional argument naming the script.

    Returns
    -------
    Path
        The normalised absolute path, or the original path when the working
        directory cannot be read.
    """
    script = Path(argument)
    if script.is_absolute():
        return Path(os.path.normpath(script))
    with contextlib.suppress(OSError):
        # A script that no longer resolves still has to render, so the
        # unresolved path is kept when only the final resolution fails.
        script = Path(f"/proc/{pid}/cwd").readlink() / script
        with contextlib.suppress(OSError):
            script = script.resolve()
    return script
