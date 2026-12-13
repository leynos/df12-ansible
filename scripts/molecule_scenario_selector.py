#!/usr/bin/env python3
"""Select the Molecule scenarios a pull request can affect.

The selection compares the pull request's head with the merge base it shares
with its base, never with the previous push, so every run covers the whole
change set. A documentation push after a role change therefore still selects
that role's scenarios, and concurrency cancellation cannot leave a role change
untested. Pushes to the default branch, scheduled runs and manual dispatches
run the whole suite.

The output is one line of space-separated Make targets (empty when nothing is
selected) plus, with ``--github-output``, ``scenarios``, ``count``, ``mode``
and ``reason`` for the workflow.
"""

from __future__ import annotations

import argparse
import dataclasses as dc
import json
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - git and make.
import sys
import tempfile
import typing as typ
from pathlib import Path

from molecule_selection_graph import Graph, GraphError, build_graph, role_dependants
from molecule_selection_policy import Selection, select

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "CommandResult",
    "CommandRunner",
    "DiffError",
    "Refs",
    "changed_paths",
    "main",
    "run_command",
    "select_for_event",
]

PULL_REQUEST: typ.Final = "pull_request"


@dc.dataclass(frozen=True, slots=True)
class Refs:
    """The two commits a pull request is compared between."""

    base: str = ""
    head: str = "HEAD"


class DiffError(RuntimeError):
    """The pull request's change set cannot be read."""


@dc.dataclass(frozen=True, slots=True)
class CommandResult:
    """What a finished command printed and how it exited."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


class CommandRunner(typ.Protocol):
    """Runs one command line; tests substitute it for ``git`` and ``make``."""

    def __call__(self, argv: cabc.Sequence[str]) -> CommandResult:
        """Run *argv* and return its result."""
        ...


def _program(name: str) -> str:
    """Return the absolute path of the executable *name*.

    Returns
    -------
    str
        The path, or *name* itself when it is not on ``PATH`` so the failure is
        reported by the caller's own process error.
    """
    return shutil.which(name) or name


def run_command(argv: cabc.Sequence[str]) -> CommandResult:
    """Run *argv* as a subprocess, resolving its program on ``PATH``.

    Returns
    -------
    CommandResult
    """
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv.
        [_program(argv[0]), *argv[1:]],
        capture_output=True,
        check=False,
        text=True,
    )
    return CommandResult(result.returncode, result.stdout, result.stderr)


def _git(runner: CommandRunner, root: Path, *args: str) -> str:
    """Run git in *root* through *runner* and return its standard output.

    Returns
    -------
    str

    Raises
    ------
    DiffError
        Raised when git exits non-zero.
    """
    result = runner(["git", "-C", str(root), *args])
    if result.returncode != 0:
        message = f"git {' '.join(args)} failed: {result.stderr.strip()}"
        raise DiffError(message)
    return result.stdout


def _gate_commands(
    runner: CommandRunner, root: Path, makefile: str, graph: Graph
) -> str:
    """Return the commands the Molecule gate would run under *makefile*.

    This is a dry run of ``test-podman`` and every scenario and cleanup target
    with the per-process instance suffix pinned, so two Makefiles that differ
    only in lint lists or other targets give identical text.

    Returns
    -------
    str

    Raises
    ------
    DiffError
        Raised when ``make`` cannot read the Makefile.
    """
    targets = [s.target for s in graph.scenarios]
    cleanups = [t.replace("scenario", "cleanup", 1) for t in targets]
    with tempfile.TemporaryDirectory() as scratch:
        path = Path(scratch) / "Makefile"
        path.write_text(makefile, encoding="utf-8")
        result = runner([
            "make",
            "-n",
            "-C",
            str(root),
            "-f",
            str(path),
            "MOLECULE_INSTANCE_SUFFIX=selection",
            "test-podman",
            *targets,
            *cleanups,
        ])
    if result.returncode != 0:
        message = f"make -n of the gate failed: {result.stderr.strip()}"
        raise DiffError(message)
    return result.stdout


def makefile_affects_molecule(
    root: Path, refs: Refs, graph: Graph, runner: CommandRunner = run_command
) -> bool:
    """Report whether the head's ``Makefile`` changes what the gate runs.

    Parameters
    ----------
    root
        The repository checkout.
    refs
        The pull request's base and head commits.
    graph
        The dependency graph.
    runner
        Runs ``git`` and ``make``.

    Returns
    -------
    bool
        ``True`` unless both Makefiles dry-run to identical gate commands.
        A command that fails raises :class:`DiffError` naming it, and the
        caller runs the whole suite.
    """
    merge_base = _git(runner, root, "merge-base", refs.base, refs.head).strip()
    before = _git(runner, root, "show", f"{merge_base}:Makefile")
    after = _git(runner, root, "show", f"{refs.head}:Makefile")
    if before == after:
        return False
    old = _gate_commands(runner, root, before, graph)
    return old != _gate_commands(runner, root, after, graph)


def changed_paths(
    root: Path, base: str, head: str, runner: CommandRunner = run_command
) -> list[str]:
    """List every path the head changes against its merge base with *base*.

    Parameters
    ----------
    root
        The repository checkout.
    base
        The pull request's base commit.
    head
        The pull request's head commit.
    runner
        Runs ``git``.

    Returns
    -------
    list[str]
        Repository-relative paths, deletions and both sides of a rename
        included.
    """
    merge_base = _git(runner, root, "merge-base", base, head).strip()
    raw = _git(
        runner, root, "diff", "--name-only", "--no-renames", "-z", merge_base, head
    )
    return [path for path in raw.split("\0") if path]


def select_for_event(
    root: Path,
    event: str,
    refs: Refs | None = None,
    runner: CommandRunner = run_command,
) -> Selection:
    """Select scenarios for one workflow event.

    Parameters
    ----------
    root
        The repository checkout.
    event
        The GitHub event name.
    refs
        The pull request's base and head commits, read only for a pull
        request.
    runner
        Runs ``git`` and ``make``.

    Returns
    -------
    Selection
        The whole suite for anything but a pull request, and also whenever the
        graph or the diff cannot be read, because a failed selection must not
        become a skipped test. The reason names the file or command at fault.
    """
    try:
        graph = build_graph(root)
    except GraphError as exc:
        return Selection((), run_all=True, reason=f"graph unreadable: {exc}")
    everything = tuple(s.target for s in graph.scenarios)
    if event != PULL_REQUEST:
        return Selection(everything, run_all=True, reason=f"full suite on {event}")
    refs = refs or Refs()
    try:
        changed = changed_paths(root, refs.base, refs.head, runner)
        affects = "Makefile" not in changed or makefile_affects_molecule(
            root, refs, graph, runner
        )
        return select(changed, graph, makefile_affects_molecule=affects)
    except DiffError as exc:
        return Selection(everything, run_all=True, reason=f"diff unreadable: {exc}")


def _makeflags(selection: Selection) -> str:
    """Return the ``MAKEFLAGS`` text that narrows the gate to *selection*.

    Make reads variable definitions from ``MAKEFLAGS`` as command-line
    assignments, with a backslash before each space inside a value, so the
    gate step can stay the unmodified ``make test-podman``.

    Returns
    -------
    str
    """
    value = " ".join(selection.targets).replace(" ", "\\ ")
    return f"MOLECULE_SCENARIO_TARGETS={value}"


def _write_outputs(selection: Selection, path: Path) -> None:
    """Append the workflow outputs for *selection* to *path*.

    Each output is one ``key=value`` line, so the reason, which can quote
    multi-line YAML, git or make error text, is collapsed to a single line: a
    stray newline would end the value and make the runner reject the file.
    """
    mode = "all" if selection.run_all else "none" if not selection.targets else "subset"
    lines = {
        "scenarios": " ".join(selection.targets),
        "count": str(len(selection.targets)),
        "mode": mode,
        "reason": " ".join(selection.reason.split()),
        "makeflags": _makeflags(selection) if mode == "subset" else "",
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.writelines(f"{key}={value}\n" for key, value in lines.items())


def _parser() -> argparse.ArgumentParser:
    """Return the command-line parser.

    Returns
    -------
    argparse.ArgumentParser
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path())
    parser.add_argument("--event", default=PULL_REQUEST)
    parser.add_argument("--base-sha", default="")
    parser.add_argument("--head-sha", default="HEAD")
    parser.add_argument("--github-output", type=Path)
    parser.add_argument(
        "--graph",
        action="store_true",
        help="print the role to dependant-scenario table as JSON and exit",
    )
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Run the selector.

    Parameters
    ----------
    argv
        Command-line arguments; the process arguments when omitted.

    Returns
    -------
    int
        Zero on success.
    """
    args = _parser().parse_args(argv)
    if args.graph:
        table = role_dependants(build_graph(args.repo))
        sys.stdout.write(json.dumps(table, indent=2) + "\n")
        return 0
    selection = select_for_event(
        args.repo,
        args.event,
        Refs(args.base_sha, args.head_sha),
    )
    sys.stdout.write(" ".join(selection.targets) + "\n")
    sys.stderr.write(f"molecule selection: {selection.reason}\n")
    if args.github_output is not None:
        _write_outputs(selection, args.github_output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
