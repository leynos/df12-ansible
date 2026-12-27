"""Read the repository Makefile structurally for contract tests.

Lint-gate contract tests pin Makefile variables and recipe tokens. Matching
raw text breaks on harmless reformatting and misses a recipe line split
across a continuation, so these helpers ask ``makeutil parse`` for its JSON
model of the Makefile, and ask ``make`` itself when a test needs the value a
variable expands to.

Examples
--------
Pin a variable's declared value and a recipe line of the ``lint`` target::

    report = makefile_report()
    version = sole_variable(report, "RUFF_VERSION")
    assert text_field(version, "raw_value") == "0.16.4"
    (lint_rule,) = target_rules(report, "lint")
    assert ("$(RUFF)", "check") in recipe_tokens(lint_rule)
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs the repository's own makeutil and make.
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPO_ROOT: typ.Final = Path(__file__).resolve().parents[1]
# A reference to a Makefile variable inside a recipe word, such as
# ``$(UV_CACHE_DIR)``.
MAKE_VARIABLE: typ.Final = re.compile(r"\$\((?P<name>[A-Za-z0-9_]+)\)")
# Both subprocess calls below run repository build tooling: makeutil parses the
# Makefile, and ``make --eval`` evaluates it. Either can wait on a recursive or
# blocking recipe, so both carry a bound that turns a stall into a named
# failure instead of a suite held open until CI kills the job.
SUBPROCESS_TIMEOUT: typ.Final = 60
MAKEFILE: typ.Final = REPO_ROOT / "Makefile"
SITE_MAKEFILE: typ.Final = REPO_ROOT / "site.mk"
# The Makefile includes ``site.mk`` when it exists. Passing an empty ``SITE_MK``
# reads the public half alone, which is what an exported tree runs.
PUBLIC_VIEW: typ.Final = ("SITE_MK=",)


def makefile_report(makefile: Path = MAKEFILE) -> cabc.Mapping[str, object]:
    """Parse a Makefile with Makeutil's structural JSON output.

    Makeutil reads one file and does not follow ``include``, so the report of
    ``Makefile`` is its public half; pass ``site.mk`` for the private half.

    Parameters
    ----------
    makefile : Path
        The file to parse; the repository ``Makefile`` by default.

    Returns
    -------
    cabc.Mapping[str, object]
        The top-level report, whose ``variables`` and ``rules`` fields list
        the parsed declarations.

    Raises
    ------
    AssertionError
        If ``makeutil`` exits unsuccessfully or its output is not a mapping.
    """  # ruff: ignore[docstring-extraneous-exception] - assertions raise it, which Pydoclint does not trace.
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argument tuple, no shell.
        ("makeutil", "parse", makefile.name),  # ruff: ignore[start-process-with-partial-path] - makeutil resolves from PATH like every gate.
        cwd=makefile.parent,
        text=True,
        capture_output=True,
        check=False,
        timeout=SUBPROCESS_TIMEOUT,
    )
    assert result.returncode == 0, f"makeutil parse failed: {result.stderr}"  # ruff: ignore[assert] - contract helper assertion reports a malformed Makefile model.
    return _mapping(json.loads(result.stdout), "Makeutil report")


def _mapping(value: object, description: str) -> cabc.Mapping[str, object]:
    """Narrow one parsed value to a string-keyed mapping.

    Returns
    -------
    cabc.Mapping[str, object]
        ``value``, once it is known to be a mapping.
    """
    assert isinstance(value, dict), f"{description} must be a mapping"  # ruff: ignore[assert] - contract helper assertion reports a malformed Makefile model.
    return typ.cast("cabc.Mapping[str, object]", value)


def items(container: cabc.Mapping[str, object], key: str) -> list[object]:
    """Return a parsed list field, treating an absent field as an empty list.

    Parameters
    ----------
    container : cabc.Mapping[str, object]
        A Makeutil report, variable, or rule mapping.
    key : str
        The field to read.

    Returns
    -------
    list[object]
        A copy of the field's members, or an empty list when it is absent.
    """
    value = container.get(key)
    if value is None:
        return []
    assert isinstance(value, list), f"{key!r} must be a list when present"  # ruff: ignore[assert] - contract helper assertion reports a malformed Makefile model.
    return list(value)


def text_field(container: cabc.Mapping[str, object], key: str) -> str:
    """Return a required string field from a parsed mapping.

    Parameters
    ----------
    container : cabc.Mapping[str, object]
        A Makeutil report, variable, or rule mapping.
    key : str
        The field to read, such as a variable's ``raw_value``.

    Returns
    -------
    str
        The field's value.
    """
    value = container.get(key)
    assert isinstance(value, str), f"{key!r} must be a string"  # ruff: ignore[assert] - contract helper assertion reports a malformed Makefile model.
    return value


def _objects(
    report: cabc.Mapping[str, object], key: str
) -> list[cabc.Mapping[str, object]]:
    """Return typed object members from one Makeutil report field.

    Returns
    -------
    list[cabc.Mapping[str, object]]
        The field's mapping members, skipping any non-mapping entries.
    """
    return [
        typ.cast("cabc.Mapping[str, object]", value)
        for value in items(report, key)
        if isinstance(value, dict)
    ]


def sole_variable(
    report: cabc.Mapping[str, object], name: str
) -> cabc.Mapping[str, object]:
    """Return exactly one parsed Makefile variable named ``name``.

    Parameters
    ----------
    report : cabc.Mapping[str, object]
        The report returned by :func:`makefile_report`.
    name : str
        The variable to find.

    Returns
    -------
    cabc.Mapping[str, object]
        The variable's parsed declaration, including its ``raw_value``.

    Raises
    ------
    AssertionError
        If the Makefile declares the variable more or fewer than once.
    """  # ruff: ignore[docstring-extraneous-exception] - assertions raise it, which Pydoclint does not trace.
    matches = [
        item for item in _objects(report, "variables") if item.get("name") == name
    ]
    assert len(matches) == 1, f"expected exactly one Makefile variable {name!r}"  # ruff: ignore[assert] - contract helper assertion reports a malformed Makefile model.
    return matches[0]


def target_rules(
    report: cabc.Mapping[str, object], target: str
) -> list[cabc.Mapping[str, object]]:
    """Return each parsed rule that declares ``target``.

    Parameters
    ----------
    report : cabc.Mapping[str, object]
        The report returned by :func:`makefile_report`.
    target : str
        The Make target to find.

    Returns
    -------
    list[cabc.Mapping[str, object]]
        Every rule naming ``target``, in Makefile order.
    """
    return [
        rule for rule in _objects(report, "rules") if target in items(rule, "targets")
    ]


def recipe_tokens(rule: cabc.Mapping[str, object]) -> list[tuple[str, ...]]:
    """Return shell token tuples for a Make rule's recipes.

    Parameters
    ----------
    rule : cabc.Mapping[str, object]
        One rule returned by :func:`target_rules`.

    Returns
    -------
    list[tuple[str, ...]]
        One tuple per recipe line, split as a shell would split it, with any
        leading ``@`` or ``+`` recipe prefix removed.
    """
    tokens: list[tuple[str, ...]] = []
    for recipe in items(rule, "recipes"):
        if not isinstance(recipe, dict):
            continue
        text = recipe.get("text")
        if isinstance(text, str):
            tokens.append(tuple(shlex.split(text.lstrip("@+"))))
    return tokens


def expanded_makefile_variable(
    name: str, *, make_arguments: cabc.Sequence[str] = ()
) -> str:
    """Return a Makefile variable expanded by make itself.

    Parameters
    ----------
    name : str
        The variable to expand.
    make_arguments : cabc.Sequence[str]
        Extra command-line arguments, such as ``PUBLIC_VIEW`` to read the
        Makefile without its site layer. The default reads the checkout as it
        stands, so a tree that carries ``site.mk`` expands the combined value
        and an exported tree expands the public one.

    Returns
    -------
    str
        The fully expanded value, as a recipe would see it.

    Raises
    ------
    AssertionError
        If ``make`` fails to evaluate the Makefile.
    """  # ruff: ignore[docstring-extraneous-exception] - assertions raise it, which Pydoclint does not trace.
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argument tuple, no shell.
        (  # ruff: ignore[start-process-with-partial-path] - make resolves from PATH like every gate.
            "make",
            "--no-print-directory",
            *make_arguments,
            f"--eval=print-{name}: ; @printf '%s' '$({name})'",
            f"print-{name}",
        ),
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=SUBPROCESS_TIMEOUT,
    )
    assert result.returncode == 0, f"make failed to expand {name}: {result.stderr}"  # ruff: ignore[assert] - contract helper assertion reports a malformed Makefile model.
    return result.stdout


def expand_make_variables(word: str, *, make_arguments: cabc.Sequence[str] = ()) -> str:
    """Return ``word`` with every Makefile variable reference replaced.

    Parameters
    ----------
    word : str
        One recipe word, which may embed ``$(NAME)`` references.
    make_arguments : cabc.Sequence[str]
        Extra ``make`` arguments, as for ``expanded_makefile_variable``.

    Returns
    -------
    str
        The word as a recipe would see it, with each reference expanded by
        ``make`` itself.
    """
    return MAKE_VARIABLE.sub(
        lambda match: expanded_makefile_variable(
            match["name"], make_arguments=make_arguments
        ),
        word,
    )


def recipe_pytest_paths(makefile: Path, target: str) -> list[Path]:
    """Return path arguments from the pytest commands in one target's recipe.

    Parameters
    ----------
    makefile : Path
        The Makefile to read; relative arguments are resolved beside it.
    target : str
        The target whose recipe is read.

    Returns
    -------
    list[Path]
        The non-option arguments of each pytest command, in recipe order.

    Raises
    ------
    AssertionError
        If the Makefile does not define the target.
    """
    recipe = re.search(
        rf"^{re.escape(target)}:.*\n(?P<body>(?:\t.*\n)+)",
        makefile.read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    )
    if recipe is None:
        message = f"{makefile.name} must define a {target} target"
        raise AssertionError(message)

    paths: list[Path] = []
    for command in recipe.group("body").splitlines():
        if " pytest " not in command:
            continue
        pytest_args = command.split(" pytest ", maxsplit=1)[1].split()
        # A variable that expands to nothing, such as PYTEST_XDIST, would
        # otherwise name the whole repository.
        expanded = (
            expand_make_variables(a, make_arguments=("-f", str(makefile)))
            for a in pytest_args
            if a[0] != "-"
        )
        paths.extend(makefile.parent / arg for arg in expanded if arg)
    return paths
