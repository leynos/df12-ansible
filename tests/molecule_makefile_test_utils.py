"""Makefile contract helpers for the parallel Molecule scenario targets.

The Makefile generates `MOLECULE_INSTANCE_SUFFIX`, schedules every
`molecule-scenario-*-rocky10` target through the scenario runner, and installs
the collection the Podman driver needs. These helpers assert that contract so
the tests that use them stay focused on the behaviour under test.
"""

import collections.abc as cabc
import re
from pathlib import Path

from coderabbit_cli_test_utils import extract_make_target
from molecule_scenario_targets import (
    MOLECULE_SCENARIO_TARGETS,
    SITE_MAKEFILE,
)

MOLECULE_SCENARIO_RULE_PATTERN = re.compile(
    r"^(molecule-scenario-[A-Za-z0-9_.-]+):", re.MULTILINE
)
MOLECULE_VARIABLE_ASSIGNMENT_PATTERN = re.compile(
    r"^(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<value>.*)$"
)

SITE_HOOK_NAME = "SITE_MOLECULE_SCENARIO_TARGETS"
SITE_HOOK_TOKEN = f"$({SITE_HOOK_NAME})"
MOLECULE_SCENARIO_TARGETS_VARIABLE = "MOLECULE_SCENARIO_TARGETS"
MOLECULE_TEST_INVOCATION = "$(MOLECULE) test -s rocky10"
MOLECULE_SUFFIX_EXPORT = "MOLECULE_INSTANCE_SUFFIX=$(MOLECULE_INSTANCE_SUFFIX)"
DEEPSEEK_TUI_TARGET = "molecule-scenario-deepseek-tui-rocky10"
DEEPSEEK_TUI_PREFIX = (
    "\tcd ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui"
)

MAKEFILE_REQUIRED_FRAGMENTS = (
    "MOLECULE_INSTANCE_SUFFIX_GENERATED :=",
    "MOLECULE_INSTANCE_SUFFIX ?=",
    "MOLECULE_JOBS ?=",
    "$(MOLECULE_CLEANUP_TARGETS):",
    "$(MOLECULE) destroy -s $(MOLECULE_CLEANUP_SCENARIO)",
)
MOLECULE_TARGET_REQUIRED_FRAGMENTS = (
    "$(MOLECULE_SCENARIO_RUNNER)",
    "--jobs $(MOLECULE_JOBS)",
    '--run-suffix "$(MOLECULE_INSTANCE_SUFFIX)"',
    "$(MOLECULE_SCENARIO_TARGETS)",
)
MOLECULE_DEPENDENCIES_REQUIRED_FRAGMENTS = (
    "$(ANSIBLE_GALAXY) collection install",
    "$(MOLECULE_COLLECTION_REQUIREMENTS)",
)


def _invocation_block(target: str, recipe: str) -> list[str]:
    """Return the recipe lines of *target* up to and including its invocation.

    The block starts at the target's first recipe line rather than at a leading
    change of directory, because a scenario may open its recipe with a shell
    prologue that owns its own cleanup. Anchoring per target is what keeps each
    scheduled target represented exactly once: a recipe that never invokes
    Molecule fails the assertion below rather than yielding no block at all.

    Returns
    -------
    list[str]
        Retained recipe lines, ending at the line that invokes Molecule.
    """
    recipe_lines = recipe.splitlines()
    invocation_indices = [
        index
        for index, line in enumerate(recipe_lines)
        if MOLECULE_TEST_INVOCATION in line
    ]
    assert invocation_indices, (  # ruff: ignore[assert] - test helper assertion
        f"{target} must invoke {MOLECULE_TEST_INVOCATION!r}"
    )
    return recipe_lines[: invocation_indices[0] + 1]


def _scenario_invocation_blocks(makefile_text: str) -> list[tuple[str, list[str]]]:
    """Return one invocation block per scheduled target, in target order.

    Returns
    -------
    list[tuple[str, list[str]]]
        Target names paired with the retained recipe lines that invoke Molecule.
    """
    return [
        (target, _invocation_block(target, extract_make_target(makefile_text, target)))
        for target in MOLECULE_SCENARIO_TARGETS
    ]


def _assert_block_wires_suffix(
    molecule_block: list[str], suffix_export: str, *, label: str
) -> None:
    """Assert *molecule_block* contains *suffix_export* on at least one line."""
    assert any(  # ruff: ignore[assert] - test helper assertion
        suffix_export in block_line for block_line in molecule_block
    ), f"{label} molecule block must export {suffix_export!r}"


def _assert_deepseek_tui_runs_from_role_directory(
    scenario_blocks: list[tuple[str, list[str]]],
) -> None:
    """Assert the deepseek_tui scenario runs from its role directory."""
    block = next(
        (lines for target, lines in scenario_blocks if target == DEEPSEEK_TUI_TARGET),
        [],
    )
    assert block, (  # ruff: ignore[assert] - test helper assertion
        f"{DEEPSEEK_TUI_TARGET} must invoke Molecule"
    )
    assert block[0].startswith(DEEPSEEK_TUI_PREFIX), (  # ruff: ignore[assert] - test helper assertion
        f"{DEEPSEEK_TUI_TARGET} must run from {DEEPSEEK_TUI_PREFIX!r}"
    )


def _missing_fragments(source: str, fragments: tuple[str, ...]) -> list[str]:
    """Return the fragments that *source* does not contain.

    Returns
    -------
    list[str]
        Fragments absent from *source*, in declaration order.
    """
    return [fragment for fragment in fragments if fragment not in source]


def _assert_fragments_present(
    source: str, fragments: tuple[str, ...], label: str
) -> None:
    """Assert *source* contains every fragment in *fragments*."""
    missing = _missing_fragments(source, fragments)
    assert not missing, f"{label} is missing {missing}"  # ruff: ignore[assert] - test helper assertion


def _scenario_cleanup_targets() -> tuple[str, ...]:
    """Return the cleanup target names derived from the scenario targets.

    Returns
    -------
    tuple[str, ...]
        Cleanup target names in scenario order.
    """
    return tuple(
        target.replace("molecule-scenario-", "molecule-cleanup-", 1)
        for target in MOLECULE_SCENARIO_TARGETS
    )


def _assert_targets_declared(makefile_text: str) -> None:
    """Assert the Makefile declares every scenario and cleanup target."""
    _assert_fragments_present(
        makefile_text, MOLECULE_SCENARIO_TARGETS, "the Makefile scenario targets"
    )
    _assert_fragments_present(
        makefile_text,
        tuple(f"{target}:" for target in _scenario_cleanup_targets()),
        "the Makefile cleanup targets",
    )


def _declared_scenario_rules(makefile_text: str) -> tuple[str, ...]:
    """Return the scenario rule names the Makefile declares.

    Returns
    -------
    tuple[str, ...]
        Declared ``molecule-scenario-*`` rule names, in file order.
    """
    return tuple(MOLECULE_SCENARIO_RULE_PATTERN.findall(makefile_text))


def _assigned_value(
    lines: cabc.Sequence[str],
    name: str,
) -> tuple[int, str] | None:
    """Return the line index and value text assigning *name*.

    Returns
    -------
    tuple[int, str] | None
        Index of the assigning line and the raw value that follows it, or
        ``None`` when the variable is unset.
    """
    for index, line in enumerate(lines):
        match = MOLECULE_VARIABLE_ASSIGNMENT_PATTERN.match(line)
        if match is not None and match.group("name") == name:
            return index, match.group("value")
    return None


def _continued_words(
    lines: cabc.Sequence[str],
    index: int,
    remainder: str,
) -> tuple[str, ...]:
    """Return the words *remainder* assigns, following its continuations.

    Returns
    -------
    tuple[str, ...]
        Value words in declaration order, across backslash continuations.
    """
    words = remainder.rstrip().removesuffix("\\").split()
    while remainder.rstrip().endswith("\\") and index < len(lines):
        remainder = lines[index]
        words.extend(remainder.rstrip().removesuffix("\\").split())
        index += 1
    return tuple(words)


def _make_variable_words(makefile_text: str, name: str) -> tuple[str, ...]:
    """Return the words a Make variable is assigned, across continuations.

    Only the recursive ``=`` assignment form is understood, because that is the
    form the Makefile uses for its scheduled-target list: whitespace-separated
    words spread over backslash-continued lines.

    Returns
    -------
    tuple[str, ...]
        Value words in declaration order, empty when the variable is unset.
    """
    lines = makefile_text.splitlines()
    assignment = _assigned_value(lines, name)
    if assignment is None:
        return ()
    index, value = assignment
    words = _continued_words(lines, index + 1, value)
    return tuple(item for word in words for item in _expand_site_hook(word))


def _expand_site_hook(word: str) -> tuple[str, ...]:
    """Expand the site layer's scenario hook where the public list names it.

    Returns
    -------
    tuple[str, ...]
        The site's scenario targets for the hook token, or the word itself.
    """
    if word != SITE_HOOK_TOKEN:
        return (word,)
    if not SITE_MAKEFILE.is_file():
        return ()
    site_lines = SITE_MAKEFILE.read_text(encoding="utf-8").splitlines()
    assignment = _assigned_value(site_lines, SITE_HOOK_NAME)
    if assignment is None:
        return ()
    index, value = assignment
    return _continued_words(site_lines, index + 1, value)


def _assert_scenario_rules_match_targets(makefile_text: str) -> None:
    """Assert the declared scenario rules are exactly the scheduled targets.

    A rule the scheduled tuple does not name would never run under `make
    molecule`, and a scheduled target with no rule fails at admission.
    """
    declared_rules = _declared_scenario_rules(makefile_text)
    # Compared as sorted lists: the site layer's rule lives in ``site.mk``, after
    # the public rules, while the scheduled order places it mid-list. The order
    # is held by the scheduled-variable check below.
    assert sorted(declared_rules) == sorted(MOLECULE_SCENARIO_TARGETS), (  # ruff: ignore[assert] - test helper assertion
        "the Makefile scenario rules must match MOLECULE_SCENARIO_TARGETS "
        f"exactly, but the Makefile declares {declared_rules}"
    )


def _assert_scheduled_variable_matches_targets(makefile_text: str) -> None:
    """Assert the scheduled-target variable is exactly the expected targets.

    The variable is checked as well as the rules, because a target can keep its
    recipe while silently dropping out of the variable, and `make molecule`
    then stops scheduling that role. A variable the Makefile never assigns is
    rejected rather than treated as vacuously empty.
    """
    scheduled = _make_variable_words(makefile_text, MOLECULE_SCENARIO_TARGETS_VARIABLE)
    assert scheduled == MOLECULE_SCENARIO_TARGETS, (  # ruff: ignore[assert] - test helper assertion
        f"the Makefile {MOLECULE_SCENARIO_TARGETS_VARIABLE} must list "
        f"MOLECULE_SCENARIO_TARGETS exactly, but lists {scheduled}"
    )


def scenario_target_for(molecule_file: Path) -> str:
    """Return the scheduled target name a discovered scenario belongs to.

    A scenario lives at ``<role_dir>/molecule/<scenario>/molecule.yml``, which
    the Makefile names ``molecule-scenario-<role>-<scenario>``, spelling the
    role directory's underscores as dashes.

    Returns
    -------
    str
        Scheduled target name for the scenario.
    """
    role_slug = molecule_file.parents[2].name.replace("_", "-")
    return f"molecule-scenario-{role_slug}-{molecule_file.parent.name}"


def assert_scenario_targets_match_discovered(
    molecule_files: cabc.Sequence[Path],
) -> None:
    """Assert the scheduled targets are exactly the discovered scenarios.

    The check runs in both directions: a Podman-backed scenario that no
    scheduled target names would never run under ``make molecule``, and a
    scheduled target with no scenario directory fails at admission.

    Parameters
    ----------
    molecule_files:
        Discovered ``molecule.yml`` paths of the Podman-backed scenarios.
    """
    discovered = {
        scenario_target_for(molecule_file) for molecule_file in molecule_files
    }
    scheduled = set(MOLECULE_SCENARIO_TARGETS)
    unscheduled = sorted(discovered - scheduled)
    undeclared = sorted(scheduled - discovered)
    assert not unscheduled, (  # ruff: ignore[assert] - test helper assertion
        f"every discovered Podman-backed scenario must be scheduled, but "
        f"{unscheduled} are not"
    )
    assert not undeclared, (  # ruff: ignore[assert] - test helper assertion
        f"every scheduled target must have a discovered scenario, but "
        f"{undeclared} have none"
    )


def assert_makefile_contract(makefile_text: str) -> None:
    """Assert the Makefile declares the suffix, job bound, and target contracts.

    The check fails when the Makefile, the ``molecule`` target, or the
    ``molecule-dependencies`` target omits a required fragment, when a scenario
    or cleanup target is undeclared, when the scheduled-target variable or the
    declared ``molecule-scenario-*`` rules are not exactly
    ``MOLECULE_SCENARIO_TARGETS``, or when a scheduled target does not invoke
    Molecule.

    Parameters
    ----------
    makefile_text:
        Contents of the top-level Makefile to check.
    """
    _assert_fragments_present(
        makefile_text, MAKEFILE_REQUIRED_FRAGMENTS, "the Makefile"
    )
    assert re.search(  # ruff: ignore[assert] - test helper assertion
        r"^molecule:[^#\n]*\bmolecule-dependencies\b", makefile_text, re.MULTILINE
    ), "the molecule target must install collections before scheduling"
    _assert_fragments_present(
        extract_make_target(makefile_text, "molecule"),
        MOLECULE_TARGET_REQUIRED_FRAGMENTS,
        "the molecule target",
    )
    _assert_fragments_present(
        extract_make_target(makefile_text, "molecule-dependencies"),
        MOLECULE_DEPENDENCIES_REQUIRED_FRAGMENTS,
        "molecule-dependencies",
    )
    _assert_targets_declared(makefile_text)
    _assert_scenario_rules_match_targets(makefile_text)
    _assert_scheduled_variable_matches_targets(makefile_text)
    _scenario_invocation_blocks(makefile_text)


def assert_scenario_targets_export_suffix(makefile_text: str) -> None:
    """Assert every scenario target exports the generated instance suffix.

    Exactly one block is extracted per scheduled target, so a scenario whose
    recipe opens with a shell prologue rather than a directory change is still
    checked, and a target that never invokes Molecule fails outright.

    Parameters
    ----------
    makefile_text:
        Contents of the top-level Makefile to check.
    """
    scenario_blocks = _scenario_invocation_blocks(makefile_text)
    for target, molecule_block in scenario_blocks:
        _assert_block_wires_suffix(molecule_block, MOLECULE_SUFFIX_EXPORT, label=target)
    _assert_deepseek_tui_runs_from_role_directory(scenario_blocks)
