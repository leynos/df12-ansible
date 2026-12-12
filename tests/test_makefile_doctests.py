"""Contract test: every docstring example this repository holds is executed.

An example that nothing runs is prose that looks like a promise. The `test`
target now passes `--doctest-modules` to the invocations that reach the modules
carrying examples, and the failure this guards against is silent: an example
added under a tree no doctest-enabled invocation covers would never run, and
nothing about the suite's output would say so.

So the assertion is made from the tree rather than from a list. Every module
holding a `>>>` line must lie under a path that a doctest-enabled pytest
invocation in the `test` target collects.

A collected path may be written through a Make variable; the contract
therefore asks `make` what the variable expands to instead of reading the
recipe's spelling and treating the tree as unreached.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT
from makefile_report import expand_make_variables

# Trees that hold no source of this repository's own: caches, virtual
# environments and vendored dependencies.
EXCLUDED_PARTS: typ.Final = frozenset({
    ".git",
    ".molecule-collections",
    ".uv-cache",
    ".uv-tools",
    ".venv",
    "node_modules",
})
EXAMPLE_MARKER: typ.Final = ">>> "
DOCTEST_FLAG: typ.Final = "--doctest-modules"
# A recipe line belongs to the target until a line appears that is neither a
# recipe nor blank.
RECIPE_LINE: typ.Final = re.compile(r"^\t(?P<body>.*)$")


def _recipe_commands(makefile: Path, target: str) -> tuple[str, ...]:
    """Return one target's recipe lines, continuations joined."""
    lines = makefile.read_text(encoding="utf-8").splitlines()
    start = next(
        index for index, line in enumerate(lines) if line.startswith(f"{target}:")
    )
    commands: list[str] = []
    pending = ""
    for line in lines[start + 1 :]:
        matched = RECIPE_LINE.match(line)
        if matched is None:
            break
        body = matched["body"].strip()
        if body.endswith("\\"):
            pending += f"{body[:-1].strip()} "
            continue
        commands.append(f"{pending}{body}".strip())
        pending = ""
    assert commands, f"the {target} target must run at least one command"
    return tuple(commands)


def _test_target_commands() -> tuple[str, ...]:
    """Return the commands `make test` runs."""
    return _recipe_commands(MAKEFILE, "test")


def _doctest_paths() -> tuple[Path, ...]:
    """Return the paths collected with `--doctest-modules` by the `test` target.

    Returns
    -------
    tuple[Path, ...]
        Absolute paths. A path written through a Make variable is resolved the
        way ``make`` resolves it, so a tree reached only through a variable is
        covered by the tree it actually names.
    """
    covered: list[Path] = []
    for command in _test_target_commands():
        tokens = command.split()
        if "pytest" not in tokens or DOCTEST_FLAG not in tokens:
            continue
        after = tokens[tokens.index("pytest") + 1 :]
        covered.extend(
            REPO_ROOT / expand_make_variables(token)
            for token in after
            if not token.startswith("-")
        )
    return tuple(covered)


def _modules_with_examples() -> tuple[Path, ...]:
    """Return every Python module in the repository holding a docstring example."""
    found = [
        path
        for path in REPO_ROOT.rglob("*.py")
        if EXCLUDED_PARTS.isdisjoint(path.parts)
        and EXAMPLE_MARKER in path.read_text(encoding="utf-8")
    ]
    assert found, "this test is meaningless if no module holds an example"
    return tuple(sorted(found))


def test_every_module_with_examples_is_collected_for_doctests() -> None:
    """No example may sit outside the paths the doctest runs collect.

    Read from the tree in both directions: the covered paths come from the
    Makefile as it is written, and the modules come from the repository as it
    is, so neither a moved module nor a narrowed invocation can pass.
    """
    covered = _doctest_paths()
    assert covered, "the test target must collect doctests somewhere"
    uncovered = [
        str(module.relative_to(REPO_ROOT))
        for module in _modules_with_examples()
        if not any(module.is_relative_to(path) for path in covered)
    ]
    assert not uncovered, (
        "these modules hold docstring examples that no doctest run collects: "
        f"{uncovered}"
    )
