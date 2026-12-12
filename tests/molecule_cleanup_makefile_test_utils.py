"""Cleanup-target contract helpers for the parallel Molecule scenario targets.

Every scheduled scenario has a matching ``molecule-cleanup-<role>-<scenario>``
target, and the scenario runner falls back on it to destroy the instance a
failed scenario leaves behind. A cleanup target pointed at another role's
directory would destroy nothing, and one pointed at another scenario would
destroy an instance the run still owns, so both are read from the scenario
rules themselves and cross-checked against the per-target variables the
Makefile cannot derive from its target list.
"""

import re

from coderabbit_cli_test_utils import extract_make_target
from molecule_makefile_test_utils import (
    MOLECULE_SCENARIO_TARGETS,
    MOLECULE_TEST_INVOCATION,
)

CLEANUP_TARGETS_VARIABLE = "$(MOLECULE_CLEANUP_TARGETS)"
CLEANUP_DIRECTORY_VARIABLE = "MOLECULE_CLEANUP_DIRECTORY"
CLEANUP_SCENARIO_VARIABLE = "MOLECULE_CLEANUP_SCENARIO"
SUFFIX_FORWARDING = "MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX)"
DESTROY_INVOCATION = "$(MOLECULE) destroy -s $(MOLECULE_CLEANUP_SCENARIO)"

_SCENARIO_RULE_DIRECTORY = re.compile(r"^\s*cd\s+(?P<argument>\S+)\s*&&", re.MULTILINE)
_SCENARIO_RULE_NAME = re.compile(r"\s-s\s+(?P<scenario>\S+)")
_CURDIR_ASSIGNMENT = re.compile(
    r'(?P<name>[A-Za-z_][A-Za-z0-9_]*)="\$\(CURDIR\)/(?P<path>[^"]*)"'
)
_CLEANUP_ASSIGNMENT = re.compile(
    rf"^(?P<target>[^\s:]+):\s*"
    rf"(?P<variable>{CLEANUP_DIRECTORY_VARIABLE}|{CLEANUP_SCENARIO_VARIABLE})"
    r"\s*(?P<default>\?)?=\s*(?P<value>.+?)\s*$",
    re.MULTILINE,
)


_CLEANUP_RULE_RECIPE = re.compile(
    rf"(?ms)^{re.escape(CLEANUP_TARGETS_VARIABLE)}:[^\n]*\n"
    r"(?P<recipe>(?:[ \t][^\n]*\n)+)"
)


def cleanup_rule_recipe(makefile_text: str) -> str:
    """Return the recipe shared by every cleanup target.

    Returns
    -------
    str
        Recipe text of the rule that serves all cleanup targets at once.
    """
    match = _CLEANUP_RULE_RECIPE.search(makefile_text)
    assert match is not None, (  # ruff: ignore[assert] - test helper assertion
        f"the Makefile must define the shared {CLEANUP_TARGETS_VARIABLE} rule"
    )
    return match.group("recipe")


def assert_cleanup_rule_wires_the_run(makefile_text: str) -> None:
    """Assert the shared cleanup rule destroys the run's own instances.

    The cleanup rule runs once per target through ``MOLECULE_CLEANUP_DIRECTORY``
    and ``MOLECULE_CLEANUP_SCENARIO``, so the suffix that names the run's
    containers and the destroy command itself are the two things the per-target
    variables cannot express. A cleanup run that drops the suffix destroys
    nothing of this run's, and one that does not call ``destroy`` leaves the
    instance behind.

    Parameters
    ----------
    makefile_text:
        Contents of the top-level Makefile to check.
    """
    recipe = cleanup_rule_recipe(makefile_text)
    assert SUFFIX_FORWARDING in recipe, (  # ruff: ignore[assert] - test helper assertion
        f"the cleanup rule must forward {SUFFIX_FORWARDING}, so it "
        f"destroys this run's instances rather than another run's"
    )
    assert DESTROY_INVOCATION in recipe, (  # ruff: ignore[assert] - test helper assertion
        f"the cleanup rule must run {DESTROY_INVOCATION!r}"
    )


def cleanup_target_for(scenario_target: str) -> str:
    """Return the cleanup target that destroys *scenario_target*'s instance.

    Returns
    -------
    str
        Cleanup target name, derived the way the Makefile derives it from the
        scheduled scenario targets.
    """
    return scenario_target.replace("molecule-scenario-", "molecule-cleanup-", 1)


def _scenario_recipe_block(scenario_target: str, makefile_text: str) -> str:
    """Return the recipe lines of *scenario_target* up to its Molecule call.

    Returns
    -------
    str
        Retained recipe lines, ending at the line that invokes Molecule.
    """
    recipe_lines = extract_make_target(makefile_text, scenario_target).splitlines()
    invocation = next(
        (
            index
            for index, line in enumerate(recipe_lines)
            if MOLECULE_TEST_INVOCATION in line
        ),
        None,
    )
    assert invocation is not None, (  # ruff: ignore[assert] - test helper assertion
        f"{scenario_target} must invoke {MOLECULE_TEST_INVOCATION!r}"
    )
    return "\n".join(recipe_lines[: invocation + 1])


def _assigned_curdir_path(block: str, name: str) -> str:
    """Return the ``$(CURDIR)``-relative path the shell variable *name* holds.

    Returns
    -------
    str
        Path the recipe assigns *name*, relative to the repository root.
    """
    assignments = {
        match.group("name"): match.group("path")
        for match in _CURDIR_ASSIGNMENT.finditer(block)
    }
    assert name in assignments, (  # ruff: ignore[assert] - test helper assertion
        f"the recipe must assign {name!r} a $(CURDIR) path before it changes into it"
    )
    return assignments[name]


def _scenario_directory(block: str, scenario_target: str) -> str:
    """Return the directory *scenario_target* invokes Molecule from.

    The recipe's working directory is the one on the last ``cd`` before the
    invocation, because a recipe that manages its own cleanup may change
    directory earlier for that. A recipe holding its role directory in a shell
    variable resolves through the ``$(CURDIR)`` assignment that sets it, so the
    check still reads a path relative to the repository root.

    Returns
    -------
    str
        Repository-relative directory the scenario runs from.
    """
    arguments = [
        match.group("argument") for match in _SCENARIO_RULE_DIRECTORY.finditer(block)
    ]
    assert arguments, (  # ruff: ignore[assert] - test helper assertion
        f"{scenario_target} must change into the role directory it tests"
    )
    argument = arguments[-1].strip('"')
    if argument.startswith("$$"):
        return _assigned_curdir_path(block, argument.removeprefix("$$"))
    return argument.removeprefix("$(CURDIR)/")


def _scenario_invocation(scenario_target: str, makefile_text: str) -> tuple[str, str]:
    """Return the directory and scenario name *scenario_target* runs.

    Returns
    -------
    tuple[str, str]
        Role directory the scenario changes into before invoking Molecule, and
        the Molecule scenario name it runs.
    """
    block = _scenario_recipe_block(scenario_target, makefile_text)
    name = _SCENARIO_RULE_NAME.search(block)
    assert name is not None, (  # ruff: ignore[assert] - test helper assertion
        f"{scenario_target} must name the Molecule scenario it runs"
    )
    return _scenario_directory(block, scenario_target), name.group("scenario")


def _cleanup_assignments(
    makefile_text: str,
) -> tuple[dict[str, str], dict[str, str], str]:
    """Return the cleanup directories, scenario overrides, and shared default.

    Returns
    -------
    tuple[dict[str, str], dict[str, str], str]
        ``MOLECULE_CLEANUP_DIRECTORY`` and ``MOLECULE_CLEANUP_SCENARIO``
        overrides keyed by cleanup target, followed by the scenario name the
        shared cleanup rule falls back to when a target sets no override.
    """
    directories: dict[str, str] = {}
    overrides: dict[str, str] = {}
    default_scenario: str | None = None
    for match in _CLEANUP_ASSIGNMENT.finditer(makefile_text):
        if match.group("default") is not None:
            assert match.group("target") == CLEANUP_TARGETS_VARIABLE, (  # ruff: ignore[assert] - test helper assertion
                f"only {CLEANUP_TARGETS_VARIABLE} may default "
                f"{CLEANUP_SCENARIO_VARIABLE}, not {match.group('target')}"
            )
            default_scenario = match.group("value")
        elif match.group("variable") == CLEANUP_DIRECTORY_VARIABLE:
            directories[match.group("target")] = match.group("value")
        else:
            overrides[match.group("target")] = match.group("value")
    assert default_scenario is not None, (  # ruff: ignore[assert] - test helper assertion
        f"the shared cleanup rule must default {CLEANUP_SCENARIO_VARIABLE}"
    )
    return directories, overrides, default_scenario


def assert_every_cleanup_target_is_mapped(makefile_text: str) -> None:
    """Assert the cleanup targets carry the mappings, and only those.

    Each scheduled scenario needs its own ``MOLECULE_CLEANUP_DIRECTORY``, so a
    target missing one would destroy from an empty directory. Holding the
    mapping to exactly the derived target list keeps an unscheduled stray from
    standing in for a missing row.

    Parameters
    ----------
    makefile_text:
        Contents of the top-level Makefile to check.
    """
    directories, _overrides, _default = _cleanup_assignments(makefile_text)
    expected = {
        cleanup_target_for(target): target for target in MOLECULE_SCENARIO_TARGETS
    }
    assert set(directories) == set(expected), (  # ruff: ignore[assert] - test helper assertion
        f"every cleanup target must set {CLEANUP_DIRECTORY_VARIABLE} exactly once; "
        f"declared {sorted(directories)}, expected {sorted(expected)}"
    )


def assert_cleanup_target_mirrors_scenario(
    scenario_target: str, makefile_text: str
) -> None:
    """Assert the cleanup target for *scenario_target* destroys its instance.

    The expected directory and scenario come from the scenario rule itself, so
    the check follows the Makefile rather than restating the table: a cleanup
    target whose directory or scenario drifts away from the scenario it belongs
    to fails here.

    Parameters
    ----------
    scenario_target:
        Scheduled ``molecule-scenario-*`` target to check the cleanup of.
    makefile_text:
        Contents of the top-level Makefile to check.
    """
    directories, overrides, default_scenario = _cleanup_assignments(makefile_text)
    cleanup = cleanup_target_for(scenario_target)
    directory, scenario = _scenario_invocation(scenario_target, makefile_text)
    assert directories.get(cleanup) == directory, (  # ruff: ignore[assert] - test helper assertion
        f"{cleanup} must destroy from {directory}, the directory "
        f"{scenario_target} runs from; got {directories.get(cleanup)!r}"
    )
    resolved = overrides.get(cleanup, default_scenario)
    assert resolved == scenario, (  # ruff: ignore[assert] - test helper assertion
        f"{cleanup} must destroy the {scenario} scenario that "
        f"{scenario_target} runs; got {resolved!r}"
    )
