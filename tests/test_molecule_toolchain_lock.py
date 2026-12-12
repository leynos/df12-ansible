"""Contracts that keep every Python entry point inside the committed lock.

The Makefile used to launch each scenario through ``uv run --with`` with an
unpinned requirement string, so the environment a scenario ran in was whatever
the index held that morning and no committed file described it. The lock only
constrains a command that opts into it: ``uv run --project <lock>`` resolves
afresh without ``--locked``, and ``--frozen`` skips the freshness check while
looking equally deliberate. These tests read the Makefile as text and each real
project as TOML, so they run offline and fail on the shape of a command rather
than on whether a resolution happens to succeed.

See docs/developers-guide.md, "The Molecule toolchain".
"""

from __future__ import annotations

import re
import tomllib
import typing as typ

import pytest
from coderabbit_cli_test_utils import MAKEFILE, REPO_ROOT

MOLECULE_PROJECT = "tools/molecule"
BDD_PROJECT = "tools/molecule-bdd"
# The projects the locked runner variables must reach. Spelled here rather than
# read from the Makefile so a variable retargeted at a different directory is a
# test failure rather than a silently consistent pair.
LOCKED_PROJECTS: typ.Final = (MOLECULE_PROJECT, BDD_PROJECT)
# The variables that launch a locked interpreter. A runner that omits `--locked`
# re-resolves; one that omits `--project` resolves against whatever directory it
# was launched from, which for a scenario recipe is the role under test.
LOCKED_RUNNERS: typ.Final = (
    "MOLECULE_TOOLCHAIN_RUN",
    "MOLECULE_BDD_RUN",
    "MOLECULE_TOOLCHAIN_SETUP",
)
# The project variables each runner must reach, and the directory each variable
# defaults to. A runner bound to the other project would still pass `--locked`
# and an absolute path, and would run the wrong controller version; the setup
# materializes both.
RUNNER_PROJECTS: typ.Final = {
    "MOLECULE_TOOLCHAIN_RUN": ("MOLECULE_TOOLCHAIN_PROJECT",),
    "MOLECULE_BDD_RUN": ("MOLECULE_BDD_PROJECT",),
    "MOLECULE_TOOLCHAIN_SETUP": ("MOLECULE_TOOLCHAIN_PROJECT", "MOLECULE_BDD_PROJECT"),
}
PROJECT_DEFAULTS: typ.Final = {
    "MOLECULE_TOOLCHAIN_PROJECT": MOLECULE_PROJECT,
    "MOLECULE_BDD_PROJECT": BDD_PROJECT,
}
# `--frozen` reads the lock without checking the manifest still agrees with it,
# which is the failure mode the freshness check exists to catch. `--no-sync`
# skips materializing the environment the command is about to run in.
FORBIDDEN_FLAGS: typ.Final = ("--frozen", "--no-sync", "--no-project")


def _variable_definitions(text: str) -> dict[str, str]:
    """Return each variable definition, with its continuations joined.

    Returns
    -------
    dict[str, str]
        The right-hand side of every ``=``, ``?=``, ``:=`` or ``define``
        definition, keyed by variable name. The locked setup is a ``define``
        because it is an overridable multi-line recipe body, so a reader that
        only matched ``VAR =`` would report the variable the runtime actually
        uses as undefined.
    """
    definitions: dict[str, str] = {}
    scanner = _DefinitionScanner()
    for line in text.splitlines():
        scanner.feed(definitions, line)
    return {name: value.rstrip("\\ ").strip() for name, value in definitions.items()}


class _DefinitionScanner:
    """Accumulate Makefile variable definitions one physical line at a time.

    Stateful because the three constructs it recognizes all outlive a single
    line: a ``define`` body runs until ``endef``, and an assignment continues
    while it ends in a backslash.
    """

    def __init__(self) -> None:
        """Start outside any ``define`` body or continued assignment."""
        self._current: str | None = None
        self._define: str | None = None

    def feed(self, definitions: dict[str, str], line: str) -> None:
        """Consume one line, appending to ``definitions`` in place.

        Each branch passes the narrowed name down and takes the next state
        back, rather than letting a helper re-read the attribute. A helper
        cannot narrow ``self._define``: type narrowing does not cross a method
        boundary, so an attribute read inside one is the full optional type.
        """
        if self._define is not None:
            self._define = _accumulate(
                definitions, self._define, line, terminator="endef"
            )
        elif self._current is not None:
            self._current = _accumulate(definitions, self._current, line)
        else:
            self._open_definition(definitions, line)

    def _open_definition(self, definitions: dict[str, str], line: str) -> None:
        """Open a ``define`` body or an assignment, whichever this line is."""
        opened = re.match(r"^define\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*$", line)
        if opened:
            name = opened.group("name")
            definitions[name] = ""
            self._define = name
            return
        match = re.match(r"(?P<name>[A-Z_][A-Z0-9_]*)\s*[:?]?=\s*(?P<rest>.*)$", line)
        if not match:
            return
        name = match.group("name")
        definitions[name] = match.group("rest")
        if match.group("rest").rstrip().endswith("\\"):
            self._current = name


def _accumulate(
    definitions: dict[str, str],
    name: str,
    line: str,
    *,
    terminator: str | None = None,
) -> str | None:
    """Append one continued line to ``name``'s definition.

    Parameters
    ----------
    definitions
        The definitions gathered so far, updated in place.
    name
        The variable whose definition is being extended.
    line
        The physical line to append.
    terminator
        The word that ends the construct, for a ``define`` body. An assignment
        ends when a line stops ending in a backslash.

    Returns
    -------
    str | None
        The name to keep accumulating, or ``None`` once the construct ends.

    Notes
    -----
    Both constructs accumulate the same way — strip the line, append it with a
    separating space — and differ only in what ends them, so one reader covers
    both rather than two that would have to agree on the spacing.
    """
    if terminator is not None and line.strip() == terminator:
        definitions[name] = definitions[name].strip()
        return None
    definitions[name] += " " + line.strip()
    if terminator is None and not line.rstrip().endswith("\\"):
        return None
    return name


def _project_digest(project: str, key: str) -> object:
    """Read one key from a toolchain project's manifest.

    Returns
    -------
    object
        The parsed value, or ``None`` when the key is absent.
    """
    manifest = REPO_ROOT / project / "pyproject.toml"
    return tomllib.loads(manifest.read_text(encoding="utf-8")).get(key)


def test_every_locked_runner_asks_for_the_lock_and_names_its_project() -> None:
    """Each runner passes ``--locked`` and an absolute ``--project``.

    Absolute because scenario recipes ``cd`` into the role under test before
    launching Molecule: a relative project would name a different tree there, or
    none at all, and the run would silently resolve against the role directory.
    """
    definitions = _variable_definitions(MAKEFILE.read_text(encoding="utf-8"))

    for name in LOCKED_RUNNERS:
        assert name in definitions, f"the Makefile must define {name}"
        definition = definitions[name]
        assert "--locked" in definition, (
            f"{name} must pass --locked; without it uv resolves afresh and the "
            "committed lock describes nothing"
        )
        for flag in FORBIDDEN_FLAGS:
            assert flag not in definition, (
                f"{name} must not pass {flag}, which bypasses the lock it claims"
            )
        for project in RUNNER_PROJECTS[name]:
            assert f"--project $(abspath $({project}))" in definition, (
                f"{name} must name {project} through an absolute path, so it "
                "resolves its own lock even from a recipe that changes directory"
            )
        assert "UV_PYTHON_PREFERENCE" not in definition, (
            f"{name} must not set the interpreter preference as a shell prefix. "
            "A prefix is inherited by every process the command launches, "
            "including suites whose children invoke uv themselves, and a leaked "
            "preference makes uv refuse the flag forms they pass. Both projects "
            "declare it in their manifest instead."
        )


def test_each_project_variable_defaults_to_its_committed_project() -> None:
    """The project variables point at the directories this repository commits.

    The runners name their projects through overridable variables, so a
    default retargeted at another directory would leave every runner contract
    above satisfied while the lock they enforce was not the one committed here.
    """
    definitions = _variable_definitions(MAKEFILE.read_text(encoding="utf-8"))

    for variable, project in PROJECT_DEFAULTS.items():
        assert definitions.get(variable) == project, (
            f"{variable} must default to {project!r}, got {definitions.get(variable)!r}"
        )
        assert (REPO_ROOT / project / "uv.lock").is_file(), (
            f"{variable}'s default {project!r} must hold a committed lock"
        )


def test_no_recipe_resolves_requirements_beside_the_lock() -> None:
    """No ``uv run`` in the Makefile reintroduces an unpinned requirement set.

    ``--with`` and ``--from`` name requirements for uv to resolve at run time.
    They are legitimate where a tool is pinned inline by the recipe that uses it
    and illegitimate where they stand in for the Molecule toolchain, so the
    prohibition is scoped to the two requirement strings that used to do so.
    """
    text = MAKEFILE.read_text(encoding="utf-8")

    for retired in (
        "--with 'molecule-plugins",
        '--with "molecule-plugins',
        "--with ansible-core",
        "--with molecule",
    ):
        assert retired not in text, (
            f"{retired!r} reintroduces a run-time resolution where the committed "
            "lock now supplies the Molecule toolchain"
        )


def test_the_scenario_project_selects_each_driver_as_an_exclusive_extra() -> None:
    """The driver is a declared extra, and the two extras cannot coexist.

    Selecting the driver by extra is what ties the plugin version to the lock.
    Declaring the conflict is what makes ``--extra`` a choice: without it a
    resolution holding both would make the loaded driver depend on which wheel
    won the entry-point name.
    """
    project = _project_digest(MOLECULE_PROJECT, "project")
    assert isinstance(project, dict), "the scenario project must declare [project]"
    optional = project.get("optional-dependencies")
    assert isinstance(optional, dict), (
        "the scenario project must declare its driver extras"
    )
    assert set(optional) >= {"podman", "docker"}, (
        f"both drivers must be selectable extras; found {sorted(optional)}"
    )

    tool = _project_digest(MOLECULE_PROJECT, "tool")
    assert isinstance(tool, dict), "the scenario project must declare [tool.uv]"
    conflicts = typ.cast("dict[str, object]", tool["uv"]).get("conflicts")
    assert conflicts == [[{"extra": "podman"}, {"extra": "docker"}]], (
        "the driver extras must be declared mutually exclusive; a resolution "
        "holding both makes the selected driver depend on wheel ordering"
    )


def test_the_makefile_selects_the_extra_from_the_driver_variable() -> None:
    """The extra comes from the driver variable, so the two cannot disagree.

    A literal extra beside a driver variable would let ``MOLECULE_DRIVER=docker``
    install the Podman plugin, and the guard that refuses an unsupported driver
    would pass while the wrong one ran.
    """
    definitions = _variable_definitions(MAKEFILE.read_text(encoding="utf-8"))
    extra = definitions.get("MOLECULE_TOOLCHAIN_EXTRA", "")

    assert extra == "$(MOLECULE_DRIVER)", (
        f"the selected extra must be the driver variable itself, got {extra!r}"
    )


def test_each_project_declares_a_floor_on_the_uv_that_wrote_its_lock() -> None:
    """A project's lock names the uv floor that produced it.

    uv's lock format is versioned and its semantics have changed between
    releases. Without the floor, an older uv would reinterpret the committed
    lock and write a different resolution rather than refusing.
    """
    for project in LOCKED_PROJECTS:
        tool = _project_digest(project, "tool")
        assert isinstance(tool, dict), f"{project} must declare [tool.uv]"
        floor = typ.cast("dict[str, object]", tool["uv"]).get("required-version")
        assert isinstance(floor, str), (
            f"{project} must declare required-version so an older uv refuses "
            "to reinterpret its lock"
        )
        assert re.fullmatch(r">=\d+(\.\d+)+", floor), (
            f"{project}'s required-version must be a version floor, got {floor!r}"
        )


def test_each_project_is_virtual_rather_than_an_installable_package() -> None:
    """The projects declare intent; they are never built or installed.

    ``package = false`` is what keeps a toolchain project from turning its
    directory into a distributable package, which is the difference between a
    dependency manifest and a second application project in the tree.
    """
    for project in LOCKED_PROJECTS:
        tool = _project_digest(project, "tool")
        assert isinstance(tool, dict), f"{project} must declare [tool.uv]"
        assert typ.cast("dict[str, object]", tool["uv"]).get("package") is False, (
            f"{project} must be a virtual project: `[tool.uv] package = false`"
        )


def test_each_project_declares_the_managed_interpreter_in_its_manifest() -> None:
    """The preference lives where it applies, not in the runner's environment.

    Set as a shell prefix it would be inherited by every process the run
    launches, and a suite that shells out to uv on its own behalf would then
    hit uv's refusal to combine a preference with an explicit flag. In the
    manifest it applies to resolving this project and to nothing else.
    """
    for project in LOCKED_PROJECTS:
        tool = _project_digest(project, "tool")
        assert isinstance(tool, dict), f"{project} must declare [tool.uv]"
        preference = typ.cast("dict[str, object]", tool["uv"]).get("python-preference")
        assert preference == "only-managed", (
            f'{project} must declare `python-preference = "only-managed"` so a '
            "host interpreter cannot leak into the locked environment; got "
            f"{preference!r}"
        )


@pytest.mark.parametrize("project", LOCKED_PROJECTS)
def test_each_project_commits_the_lock_its_manifest_resolves_to(project: str) -> None:
    """Every project's lock names the project its manifest declares.

    A lock copied from the other project would resolve, and would carry the
    wrong controller version, so the root package name is the cheapest check
    that the two files belong together.
    """
    manifest = tomllib.loads(
        (REPO_ROOT / project / "pyproject.toml").read_text(encoding="utf-8")
    )
    lock = tomllib.loads((REPO_ROOT / project / "uv.lock").read_text(encoding="utf-8"))
    declared = typ.cast("dict[str, object]", manifest["project"])["name"]

    root_packages = [
        package
        for package in typ.cast("list[dict[str, object]]", lock["package"])
        if "virtual" in typ.cast("dict[str, object]", package.get("source") or {})
    ]
    names = [package["name"] for package in root_packages]

    assert names == [declared], (
        f"{project}/uv.lock must describe the root package {declared!r}, "
        f"found {names!r}"
    )


def test_the_bdd_project_keeps_pytest_below_the_release_pytest_bdd_breaks() -> None:
    """The BDD manifest bounds pytest where pytest-bdd 9.0 stops working.

    pytest-bdd 9.0 reads a fixture attribute that pytest 9.2 removed. The lock
    holds a compatible release today, but only the manifest constrains the next
    ``uv lock``, so a relock without the bound would resolve a pytest the suite
    cannot import its scenarios under.
    """
    project = typ.cast("dict[str, object]", _project_digest(BDD_PROJECT, "project"))
    dependencies = typ.cast("list[str]", project["dependencies"])
    pytest_requirements = [
        requirement
        for requirement in dependencies
        if re.match(r"pytest(?![-\w])", requirement)
    ]

    assert pytest_requirements == ["pytest>=8,<9.2"], (
        f"{BDD_PROJECT} must declare `pytest>=8,<9.2` until pytest-bdd supports "
        f"pytest 9.2; found {pytest_requirements!r}"
    )
