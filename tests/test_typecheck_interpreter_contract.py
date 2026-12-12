"""Contract test for the interpreter each typecheck lane names.

``ty`` infers the Python version to check against from the environment it
discovers, so the same sources can pass or fail according to the machine rather
than on their own merits. Every typecheck lane therefore names the managed-host
interpreter explicitly, ``$(PYTHON_VERSION)``, the release the hosts run.

The recipe assertion compares token sequences, and the interpreter reference in
it is the Makefile variable, because that is what the recipe text contains.
"""

from __future__ import annotations

import shlex
import typing as typ

from makefile_report import (
    makefile_report,
    recipe_tokens,
    sole_variable,
    target_rules,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# How the application interpreter is written in a recipe, as consecutive tokens.
APPLICATION_PYTHON_TOKENS: typ.Final = ("--python", "$(PYTHON_VERSION)")
# Runner variables a typecheck recipe may begin with. The collection lane runs
# through the locked BDD project's runner, whose definition is where its
# interpreter is named, so the recipe is read with that definition spliced in.
RUNNER_VARIABLES: typ.Final = ("MOLECULE_BDD_RUN",)


def _typecheck_recipes() -> list[tuple[str, ...]]:
    """Return the tokenised recipe lines of the typecheck target."""
    report = makefile_report()
    (rule,) = target_rules(report, "typecheck")
    return [
        _with_runner_spliced(report, tokens)
        for tokens in recipe_tokens(rule)
        if any(token.startswith("ty") for token in tokens)
    ]


def _with_runner_spliced(
    report: cabc.Mapping[str, object], tokens: tuple[str, ...]
) -> tuple[str, ...]:
    """Replace a leading runner variable with its definition's tokens."""
    if not tokens or tokens[0] not in {f"$({name})" for name in RUNNER_VARIABLES}:
        return tokens
    raw = sole_variable(report, tokens[0][2:-1]).get("raw_value")
    assert isinstance(raw, str), f"{tokens[0]} must have a textual definition"
    return (*shlex.split(raw.replace("\\\n", " ")), *tokens[1:])


def _contains_sequence(tokens: tuple[str, ...], sequence: tuple[str, ...]) -> bool:
    """Return whether ``sequence`` appears as consecutive members of ``tokens``."""
    width = len(sequence)
    return any(
        tokens[index : index + width] == sequence for index in range(len(tokens))
    )


def test_application_lanes_keep_the_managed_host_interpreter() -> None:
    """The application packages stay on the interpreter the hosts run.

    Moving a lane onto another interpreter would quietly stop checking the
    packages against the release they are provisioned onto.
    """
    recipes = _typecheck_recipes()
    assert recipes, "typecheck must check the application packages"

    drifted = [
        tokens
        for tokens in recipes
        if not _contains_sequence(tokens, APPLICATION_PYTHON_TOKENS)
    ]
    assert not drifted, (
        "every typecheck recipe must keep --python $(PYTHON_VERSION); "
        f"drifted: {drifted!r}"
    )
