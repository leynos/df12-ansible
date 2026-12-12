"""Contract tests for the Interrogate docstring-coverage gate.

``make lint`` runs a pinned Interrogate release with ``--config`` pointing at
the root ``pyproject.toml``, so the gate's policy lives in
``[tool.interrogate]`` rather than in command-line flags. These tests pin both
halves: the configuration the gate reads, and the Makefile and CI wiring that
decide which release reads it and which paths it scans. Each pinned value is
the reviewed expectation, so changing one is a conscious decision recorded
beside the assertion that compares it with what the gate actually uses.
"""

import shlex
import subprocess
import tomllib
import typing as typ
from fnmatch import fnmatch
from pathlib import Path

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st
from makefile_report import (
    PUBLIC_VIEW,
    REPO_ROOT,
    SUBPROCESS_TIMEOUT,
    expanded_makefile_variable,
    items,
    makefile_report,
    recipe_tokens,
    sole_variable,
    target_rules,
    text_field,
)

INTERROGATE_VERSION: typ.Final = "1.7.0"
INTERROGATE_FAIL_UNDER: typ.Final = 100
INTERROGATE_CLI_TOKENS: typ.Final = (
    "$(UV_ENV)",
    "$(UV)",
    "tool",
    "run",
    "--from",
    "interrogate==$(INTERROGATE_VERSION)",
    "interrogate",
)
INTERROGATE_LINT_TOKENS: typ.Final = ("$(MAKE)", "interrogate")
INTERROGATE_INVOCATION: typ.Final = (
    "$(INTERROGATE) --config $(INTERROGATE_CONFIG_FILE) $(INTERROGATE_PATHS)"
)
INTERROGATE_CONFIG_FILE_EXPRESSION: typ.Final = (
    "$(abspath $(dir $(MAKEFILE_PATH))pyproject.toml)"
)
# The reviewed public scan roots: repository tests, the scripts CI runs, and
# everything under ansible/ (the collections' modules and tests, plus the
# Molecule fixtures under roles). The private repository appends the
# transitional rust-cleanup package and its replay tools through
# ``SITE_INTERROGATE_PATHS``; ``tests/site/test_site_gate_coverage.py`` pins them.
INTERROGATE_ROOTS: typ.Final = ("tests", "scripts", "ansible")
# Every toggle that would silently drop a class of definitions from the count.
# Each stays off so the threshold means what it says.
INTERROGATE_IGNORE_TOGGLES: typ.Final = (
    "ignore-init-method",
    "ignore-init-module",
    "ignore-magic",
    "ignore-module",
    "ignore-nested-classes",
    "ignore-nested-functions",
    "ignore-overloaded-functions",
    "ignore-private",
    "ignore-property-decorators",
    "ignore-semiprivate",
    "ignore-setters",
)
# The reviewed name patterns Interrogate may skip. Empty: every undocumented
# definition is fixed with a docstring rather than excused.
INTERROGATE_IGNORE_REGEX: typ.Final = frozenset[str]()
# The reviewed path exclusions: uv's own cache and tool store. A recipe that
# changed into a role directory used to create these beside the role, and
# Interrogate walks them because it reads no `.gitignore`. They hold vendored
# third-party packages, so counting them measures someone else's docstrings.
INTERROGATE_EXCLUDE: typ.Final = frozenset({"*/.uv-cache/*", "*/.uv-tools/*"})
# The directory names those patterns exclude, plus near misses that only share
# their prefix and must stay counted.
UV_STORAGE_NAMES: typ.Final = (".uv-cache", ".uv-tools")
UV_STORAGE_LOOKALIKES: typ.Final = (".uv-cache-other", ".uv-tools-other")
# A path component: one of the storage names, a near miss, or arbitrary text.
# The alphabet keeps ``fnmatch`` wildcards out, so the only wildcard in play is
# the ``*`` Interrogate appends to each pattern.
_PATH_COMPONENT: typ.Final = st.one_of(
    st.sampled_from((*UV_STORAGE_NAMES, *UV_STORAGE_LOOKALIKES)),
    st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"),
            whitelist_characters="._-",
        ),
        min_size=1,
        max_size=12,
    ).filter(lambda value: value not in {"", ".", ".."}),
)
WORKFLOW_PATH: typ.Final = REPO_ROOT / ".github/workflows/lint-test.yml"


def _interrogate_config() -> dict[str, object]:
    """Return the ``[tool.interrogate]`` table the gate reads."""
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return typ.cast("dict[str, object]", config["tool"]["interrogate"])


def _string_list(config: dict[str, object], key: str) -> list[str]:
    """Return one list-of-strings setting, failing clearly on another shape."""
    value = config.get(key)
    assert isinstance(value, list), f"[tool.interrogate] {key} must be a list"
    assert all(isinstance(item, str) for item in value), (
        f"[tool.interrogate] {key} must list strings, got {value!r}"
    )
    return typ.cast("list[str]", value)


def test_interrogate_threshold_is_complete_coverage() -> None:
    """The configuration, not a command-line flag, sets the 100% threshold."""
    fail_under = _interrogate_config().get("fail-under")
    assert fail_under == INTERROGATE_FAIL_UNDER, (
        f"[tool.interrogate] fail-under must be {INTERROGATE_FAIL_UNDER}, "
        f"got {fail_under!r}"
    )


def test_interrogate_exclude_matches_reviewed_set() -> None:
    """Only uv-generated storage is excluded from the count.

    ``make lint`` already chooses the scanned trees through
    ``INTERROGATE_PATHS``, so an exclusion here can only remove code from
    inside them. First-party code, test modules included, must stay counted;
    the sole reviewed exception is uv's own cache and tool store.
    """
    excluded = frozenset(_string_list(_interrogate_config(), "exclude"))
    assert excluded == INTERROGATE_EXCLUDE, (
        "[tool.interrogate] exclude must match the reviewed set; "
        f"unexpected={sorted(excluded - INTERROGATE_EXCLUDE)!r}, "
        f"missing={sorted(INTERROGATE_EXCLUDE - excluded)!r}"
    )


def test_interrogate_exclude_patterns_are_separator_bounded() -> None:
    """Each exclusion names a nested directory rather than a name prefix.

    Interrogate appends ``*`` to a pattern and matches with ``fnmatch``, where
    ``*`` is any run of characters, separators included. A pattern lacking its
    leading or trailing separator would also hide a first-party
    ``.uv-cache-other/`` tree, or a file whose name merely ends in the cache
    name.
    """
    patterns = _string_list(_interrogate_config(), "exclude")
    unbounded = [
        pattern
        for pattern in patterns
        if not (pattern.startswith("*/") and pattern.endswith("/*"))
    ]
    assert not unbounded, (
        "[tool.interrogate] exclude patterns must be separator-bounded, so "
        f"each starts with '*/' and ends with '/*': {unbounded!r}"
    )


def test_interrogate_exclude_patterns_match_no_tracked_python_file() -> None:
    """No first-party Python file is hidden by an exclusion pattern.

    The probe reproduces Interrogate's own match, ``fnmatch(path, pattern +
    "*")``, for both the repository-relative and the absolute spelling of every
    path Git tracks.
    """
    patterns = _string_list(_interrogate_config(), "exclude")
    matched = [
        f"{pattern!r} hides {path}"
        for file in _tracked_python_files()
        for path in (file, str(REPO_ROOT / file))
        for pattern in patterns
        if fnmatch(path, f"{pattern}*")
    ]
    assert not matched, (
        f"[tool.interrogate] exclude must not hide first-party code: {matched[:5]!r}"
    )


def _matches_exclusion(path: str, patterns: tuple[str, ...]) -> bool:
    """Reproduce Interrogate's own exclusion match for one candidate path."""
    return any(fnmatch(path, f"{pattern}*") for pattern in patterns)


def _names_nested_storage(path: str) -> bool:
    """Return whether ``path`` holds a storage directory below its first part."""
    parts = path.split("/")
    return any(
        part in UV_STORAGE_NAMES and 0 < index < len(parts) - 1
        for index, part in enumerate(parts)
    )


@given(
    absolute=st.booleans(),
    components=st.lists(_PATH_COMPONENT, min_size=1, max_size=6),
)
def test_exclusion_patterns_match_the_documented_component_rule(
    absolute: bool, components: list[str]
) -> None:
    """An exclusion fires exactly when a storage directory sits below a root.

    Interrogate appends ``*`` to each pattern and matches with ``fnmatch``,
    where ``*`` also crosses separators. ``*/.uv-cache/*`` therefore means: a
    ``.uv-cache`` component with at least one component before it and at least
    one after. This property states that meaning componentwise and checks the
    patterns agree for relative and absolute paths at any depth, while the
    prefix lookalikes never match. The separate contract test pins the pattern
    text, so this one can exercise the reviewed set without re-reading the
    configuration for every generated path.
    """
    patterns = tuple(sorted(INTERROGATE_EXCLUDE))
    path = "/".join(["", *components] if absolute else components)
    assert _matches_exclusion(path, patterns) == _names_nested_storage(path), (
        f"exclusion of {path!r} must follow the component rule: {patterns!r}"
    )


def test_interrogate_ignore_regex_matches_reviewed_set() -> None:
    """Only reviewed name patterns may be exempted from documentation."""
    ignored = frozenset(_string_list(_interrogate_config(), "ignore-regex"))
    assert ignored == INTERROGATE_IGNORE_REGEX, (
        "[tool.interrogate] ignore-regex must match the reviewed set; "
        f"unexpected={sorted(ignored - INTERROGATE_IGNORE_REGEX)!r}, "
        f"missing={sorted(INTERROGATE_IGNORE_REGEX - ignored)!r}"
    )


@pytest.mark.parametrize("toggle", INTERROGATE_IGNORE_TOGGLES)
def test_interrogate_ignore_toggle_is_off(toggle: str) -> None:
    """Each class-wide ignore toggle is declared and switched off."""
    assert _interrogate_config().get(toggle) is False, (
        f"[tool.interrogate] {toggle} must be declared false"
    )


def test_interrogate_cli_is_pinned_and_config_driven() -> None:
    """The Makefile runs the pinned release against the root configuration."""
    report = makefile_report()

    version = sole_variable(report, "INTERROGATE_VERSION")
    assert text_field(version, "raw_value") == INTERROGATE_VERSION, (
        "INTERROGATE_VERSION must pin the reviewed release"
    )
    cli = sole_variable(report, "INTERROGATE")
    assert tuple(shlex.split(text_field(cli, "raw_value"))) == (
        INTERROGATE_CLI_TOKENS
    ), "INTERROGATE must invoke the pinned Interrogate release"
    config_file = sole_variable(report, "INTERROGATE_CONFIG_FILE")
    assert text_field(config_file, "raw_value") == (
        INTERROGATE_CONFIG_FILE_EXPRESSION
    ), "INTERROGATE_CONFIG_FILE must resolve pyproject.toml from the Makefile"
    assert Path(expanded_makefile_variable("INTERROGATE_CONFIG_FILE")) == (
        REPO_ROOT / "pyproject.toml"
    ), "INTERROGATE_CONFIG_FILE must expand to the repository pyproject.toml"
    (lint_rule,) = target_rules(report, "lint")
    assert INTERROGATE_LINT_TOKENS in recipe_tokens(lint_rule), (
        "lint must run the interrogate gate target"
    )
    (gate_rule,) = target_rules(report, "interrogate")
    (gate_recipe,) = items(gate_rule, "recipes")
    assert isinstance(gate_recipe, dict), "interrogate must have one parsed recipe"
    assert INTERROGATE_INVOCATION in text_field(gate_recipe, "text"), (
        "interrogate must run Interrogate over INTERROGATE_PATHS with --config"
    )


def test_interrogate_report_lists_every_missed_definition() -> None:
    """The report the gate scans for MISSED rows is the detailed one.

    Interrogate prints per-definition MISSED rows only at ``verbose = 2``;
    without them ``make interrogate`` would fall back to the rounded
    percentage alone.
    """
    config = _interrogate_config()
    assert config.get("verbose") == 2, "[tool.interrogate] verbose must be 2"
    assert config.get("omit-covered-files") is True, (
        "[tool.interrogate] omit-covered-files must be true so the report "
        "lists only files with gaps"
    )


def _is_under(path: str, root: str) -> bool:
    """Return whether ``path`` is ``root`` or lies beneath it."""
    return path == root or path.startswith(f"{root}/")


def _tracked_python_files() -> list[str]:
    """Return every Python file Git tracks, relative to the repository root."""
    result = subprocess.run(
        ("git", "ls-files", "*.py"),
        check=True,
        capture_output=True,
        cwd=REPO_ROOT,
        text=True,
        timeout=SUBPROCESS_TIMEOUT,
    )
    return result.stdout.splitlines()


def test_interrogate_paths_are_the_reviewed_disjoint_roots() -> None:
    """The public scan names the reviewed directory roots, none inside another."""
    paths = expanded_makefile_variable(
        "INTERROGATE_PATHS", make_arguments=PUBLIC_VIEW
    ).split()
    assert tuple(paths) == INTERROGATE_ROOTS, (
        f"INTERROGATE_PATHS must be {INTERROGATE_ROOTS!r}, got {tuple(paths)!r}"
    )
    nested = [
        (path, root)
        for path in paths
        for root in paths
        if path != root and _is_under(path, root)
    ]
    assert not nested, (
        "INTERROGATE_PATHS roots must be disjoint, or Interrogate counts a "
        f"file once per root that reaches it: {nested!r}"
    )


def test_interrogate_paths_reach_every_tracked_python_file() -> None:
    """No tracked Python file, whatever its tree, escapes the docstring gate."""
    paths = expanded_makefile_variable("INTERROGATE_PATHS").split()
    unscanned = [
        file
        for file in _tracked_python_files()
        if not any(_is_under(file, root) for root in paths)
    ]
    assert not unscanned, (
        "INTERROGATE_PATHS must reach every tracked Python file; add a root "
        f"for: {unscanned!r}"
    )


def test_interrogate_paths_cover_every_linted_python_path() -> None:
    """Everything Ruff and Pylint lint is also held to the docstring gate."""
    paths = expanded_makefile_variable("INTERROGATE_PATHS").split()
    unscanned = [
        path
        for path in expanded_makefile_variable("PYTHON_PATHS").split()
        if not any(_is_under(path, root) for root in paths)
    ]
    assert not unscanned, f"INTERROGATE_PATHS must cover PYTHON_PATHS: {unscanned!r}"


def test_ci_pins_the_makefile_interrogate_release() -> None:
    """CI runs the same Interrogate release the Makefile pins by default."""
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    environment = workflow["jobs"]["lint-test"]["env"]
    assert environment.get("INTERROGATE_VERSION") == INTERROGATE_VERSION, (
        "lint-test must pin INTERROGATE_VERSION to the Makefile default, got "
        f"{environment.get('INTERROGATE_VERSION')!r}"
    )
