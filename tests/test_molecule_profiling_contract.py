"""Contract tests for the scenario task-profile wiring.

Issue #287 turns on ``ansible.posix.profile_tasks`` for every scenario the
Molecule gate schedules. Enabling a callback is a change to the configuration
26 separate files happen to duplicate, so the failure modes here are the quiet
ones: a new scenario that never enables it, a scenario that drops the key when
something else in its provisioner block is edited, or one that switches the
callback off again from ``provisioner.env`` where nothing reading the YAML would
see it.

The behavioural suite in :mod:`test_molecule_profiling_behaviour` proves the
seam produces timing output for one disposable scenario. These tests are the
cheap complement: they cover every scheduled scenario, and they are the ones
that fail when a file is edited in a way no reviewer would notice. See
``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import ast
import typing as typ
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]  # PyYAML has no type information.
from coderabbit_cli_test_utils import REPO_ROOT
from molecule_makefile_test_utils import (
    MOLECULE_SCENARIO_TARGETS,
    assert_scenario_targets_match_discovered,
    scenario_target_for,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PROFILE_CALLBACK: typ.Final[str] = "ansible.posix.profile_tasks"
CALLBACKS_KEY: typ.Final[str] = "callbacks_enabled"
DEFAULTS_KEY: typ.Final[str] = "defaults"
# Variables a scenario may not set: each one displaces the configuration
# Molecule renders from ``config_options``, which is the seam the callback is
# enabled through. ``ANSIBLE_CALLBACKS_ENABLED`` would additionally let one
# scenario redefine the callback set behind the YAML's back, and
# ``ANSIBLE_STDOUT_CALLBACK`` would replace the output the parser reads.
FORBIDDEN_ENVIRONMENT: typ.Final[frozenset[str]] = frozenset({
    "ANSIBLE_CONFIG",
    "ANSIBLE_CALLBACKS_ENABLED",
    "ANSIBLE_STDOUT_CALLBACK",
})
# The playbook configurations a scenario may not replace, for the same reason:
# ``ansible.cfg`` is where the rendered callback list lives.
FORBIDDEN_CONFIG_OPTIONS: typ.Final[frozenset[str]] = frozenset({"defaults"})
REQUIREMENTS_PATH: typ.Final = REPO_ROOT / "ansible" / "requirements.yml"
BEHAVIOUR_PATH: typ.Final = REPO_ROOT / "tests" / "test_molecule_profiling_behaviour.py"
# The variable ``make test-molecule-profiling`` sets and ``make test`` does
# not. The behavioural suite reads it to decide whether it can run at all, so
# it is the thing the guard exists to protect.
RUN_VARIABLE_NAME: typ.Final[str] = "MOLECULE_PROFILING_RUN"
POSIX_COLLECTION: typ.Final[str] = "ansible.posix"
POSIX_VERSION: typ.Final[str] = "2.2.0"
# The callback resolves out of the collection tree the gate installs from
# ``ansible/requirements.yml``, so the scenario YAML and the pinned version
# have to agree on a name the collection still ships.
CALLBACK_COLLECTION_PREFIX: typ.Final[str] = f"{POSIX_COLLECTION}."


def _scenario_files() -> tuple[Path, ...]:
    """Return every scenario config the Makefile schedules, in target order.

    Returns
    -------
    tuple[Path, ...]
        Scenario ``molecule.yml`` paths, ordered as ``MOLECULE_SCENARIO_TARGETS``
        names them.
    """
    by_target = {
        scenario_target_for(path): path
        for path in sorted(REPO_ROOT.joinpath("ansible").rglob("molecule.yml"))
    }
    assert_scenario_targets_match_discovered(tuple(by_target.values()))
    return tuple(by_target[target] for target in MOLECULE_SCENARIO_TARGETS)


SCENARIO_FILES: typ.Final[tuple[Path, ...]] = _scenario_files()
SCENARIO_CASES: typ.Final[tuple[tuple[str, Path], ...]] = tuple(
    (scenario_target_for(path), path) for path in SCENARIO_FILES
)


def _scenario_id(case: tuple[str, Path]) -> str:
    """Return the scheduled target name a parametrized case is for."""
    return case[0]


def _config(path: Path) -> dict[str, typ.Any]:
    """Return one scenario's parsed configuration.

    Returns
    -------
    dict[str, Any]
        The scenario's YAML, which every other helper narrows field by field.
    """
    return typ.cast("dict[str, typ.Any]", yaml.safe_load(path.read_text("utf-8")))


def _defaults(config: dict[str, typ.Any]) -> dict[str, typ.Any]:
    """Return one scenario's ``provisioner.config_options.defaults`` mapping.

    Returns
    -------
    dict[str, Any]
        The defaults mapping, empty when the scenario declares none.
    """
    provisioner = typ.cast("dict[str, typ.Any]", config.get("provisioner") or {})
    options = typ.cast("dict[str, typ.Any]", provisioner.get("config_options") or {})
    return typ.cast("dict[str, typ.Any]", options.get(DEFAULTS_KEY) or {})


def _enabled_callbacks(defaults: cabc.Mapping[str, typ.Any]) -> tuple[str, ...]:
    """Return the callback names a defaults mapping enables.

    Returns
    -------
    tuple[str, ...]
        Names in declaration order, with blank entries removed, because
        Ansible accepts a comma-separated list in one value.
    """
    value = defaults.get(CALLBACKS_KEY)
    if not isinstance(value, str):
        return ()
    return tuple(name.strip() for name in value.split(",") if name.strip())


@pytest.mark.parametrize("case", SCENARIO_CASES, ids=_scenario_id)
def test_every_scheduled_scenario_enables_task_profiling(
    case: tuple[str, Path],
) -> None:
    """Every scheduled scenario must enable the profile_tasks callback.

    A scenario that skips the key contributes no timings to the retained log,
    and its log reads exactly like a run whose callback failed to load, so the
    omission is invisible in the evidence it was meant to provide.
    """
    target, path = case
    names = _enabled_callbacks(_defaults(_config(path)))

    assert PROFILE_CALLBACK in names, (
        f"{target} ({path.relative_to(REPO_ROOT)}) must enable {PROFILE_CALLBACK} "
        f"in provisioner.config_options.defaults; it enables {list(names)}"
    )


@pytest.mark.parametrize("case", SCENARIO_CASES, ids=_scenario_id)
def test_every_scheduled_scenario_keeps_its_other_configuration(
    case: tuple[str, Path],
) -> None:
    """Enabling the callback must not displace what a scenario already set.

    The key is added beside ``interpreter_python``, ``gathering`` and the
    fact-cache settings, so this asserts the callback arrived without any of
    them leaving: a scenario whose callback was enabled by rewriting its
    ``defaults`` mapping would otherwise pass the test above.
    """
    target, path = case
    defaults = _defaults(_config(path))
    required = {"interpreter_python", "gathering", "fact_caching"}

    assert required <= set(defaults), (
        f"{target} must keep {sorted(required)} alongside {CALLBACKS_KEY}; "
        f"it declares {sorted(defaults)}"
    )
    fact_cache = defaults.get("fact_caching_connection")
    assert isinstance(fact_cache, str), f"{target} must keep a fact_caching_connection"
    assert "MOLECULE_INSTANCE_SUFFIX" in fact_cache, (
        f"{target}'s fact cache ({fact_cache!r}) must stay isolated per run"
    )


@pytest.mark.parametrize("case", SCENARIO_CASES, ids=_scenario_id)
def test_no_scenario_disables_the_callback_from_its_environment(
    case: tuple[str, Path],
) -> None:
    """No scenario may override the callback configuration from its environment.

    ``provisioner.env`` is applied to the Molecule subprocess, so an entry
    there wins over the configuration Molecule renders -- including one that
    disables the very callback the defaults mapping enables. Nothing that reads
    the YAML alone would notice.
    """
    target, path = case
    provisioner = typ.cast("dict[str, typ.Any]", _config(path).get("provisioner") or {})
    environment = typ.cast("dict[str, typ.Any]", provisioner.get("env") or {})
    forbidden = sorted(FORBIDDEN_ENVIRONMENT & set(environment))

    assert not forbidden, (
        f"{target} must not set {forbidden} in provisioner.env; the callback "
        f"is enabled through {DEFAULTS_KEY}, which those variables displace"
    )


def test_the_requirements_pin_the_collection_the_callback_comes_from() -> None:
    """The callback's collection must stay pinned to the version CI installs.

    ``ansible.posix.profile_tasks`` resolves out of a collection the gate
    installs from ``ansible/requirements.yml``. An unpinned or removed entry
    would let the callback change or vanish between two runs compared as a
    baseline, which is exactly the comparison this evidence exists for.
    """
    requirements = typ.cast(
        "dict[str, typ.Any]", yaml.safe_load(REQUIREMENTS_PATH.read_text("utf-8"))
    )
    collections = {
        entry.get("name"): entry.get("version")
        for entry in typ.cast("list[dict[str, typ.Any]]", requirements["collections"])
    }

    assert PROFILE_CALLBACK.startswith(CALLBACK_COLLECTION_PREFIX), (
        "this test is written against a callback from a pinned collection"
    )
    assert collections.get(POSIX_COLLECTION) == POSIX_VERSION, (
        f"ansible/requirements.yml must pin {POSIX_COLLECTION} to "
        f"{POSIX_VERSION}, but declares {collections.get(POSIX_COLLECTION)!r}"
    )


def test_the_profiling_gate_is_not_wired_into_the_container_gate() -> None:
    """The profiling suite must not need Podman to run.

    The seam it proves is a configuration seam, and the fixture runs against
    the localhost, so the suite belongs to the ordinary test gate. Wiring it
    into ``test-podman`` would make a per-pull-request proof wait for the
    container lane, and would put a second Molecule invocation inside a lane
    whose worker bound is sized for the scenario inventory.
    """
    makefile = (REPO_ROOT / "Makefile").read_text("utf-8")
    podman_target = makefile.split("test-podman:", 1)[1].split("\n\n", 1)[0]

    assert "test-molecule-profiling" not in podman_target, (
        "make test-podman must not depend on the profiling suite"
    )


def _decorator_names(node: ast.FunctionDef) -> set[str]:
    """Return the names a function is decorated with.

    Returns
    -------
    set[str]
        Each decorator's own name, with any attribute path flattened, so
        ``@pytest.mark.parametrize`` and ``@profiling_runner`` are read alike.
    """
    names: set[str] = set()
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        names.add(ast.unparse(target))
    return names


def _behaviour_module() -> ast.Module:
    """Return the behavioural suite parsed as a syntax tree.

    Returns
    -------
    ast.Module
        The parsed suite, which the checks below read rather than its text.
    """
    return ast.parse(BEHAVIOUR_PATH.read_text("utf-8"))


def _string_constants(module: ast.Module) -> dict[str, str]:
    """Return the module's plain string constant assignments.

    The suite names the runner variable once in a constant and reads it
    through that name, so a check that matched the literal text would find
    nothing. Resolving the constants is what lets the check follow the name
    the suite actually uses, and it stays correct if the constant is renamed.

    Returns
    -------
    dict[str, str]
        Constant name to its literal value, for module-level assignments only.
    """
    constants: dict[str, str] = {}
    for node in module.body:
        # The suite annotates its constants, so they parse as AnnAssign.
        match node:
            case ast.AnnAssign():
                targets, value = [node.target], node.value
            case ast.Assign():
                targets, value = node.targets, node.value
            case _:
                continue
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            continue
        constants |= {
            target.id: value.value for target in targets if isinstance(target, ast.Name)
        }
    return constants


def _reads_runner_variable(node: ast.AST, constants: dict[str, str]) -> bool:
    """Report whether a function body reads the variable the gate sets."""
    for call in ast.walk(node):
        if not isinstance(call, ast.Call) or ast.unparse(call.func) != "os.environ.get":
            continue
        if not call.args:
            continue
        argument = ast.unparse(call.args[0])
        if constants.get(argument, argument) == RUN_VARIABLE_NAME:
            return True
    return False


def _called_names(node: ast.AST) -> set[str]:
    """Return the plain names a function body calls."""
    return {
        ast.unparse(call.func)
        for call in ast.walk(node)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
    }


def _runner_dependent_names(module: ast.Module) -> set[str]:
    """Return the names that cannot be used without the real Molecule runner.

    The seed is the helper that reads the variable the gate sets: a caller of
    it needs the runner, and so does a caller of *that* caller, because a
    fixture returning a tree built by someone who needed the runner needs it
    just as much. Following the call graph rather than naming the fixtures
    here means the check survives a rename or a new fixture.

    Returns
    -------
    set[str]
        Function names whose use implies a real Molecule run.
    """
    functions = {
        node.name: node
        for node in module.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    constants = _string_constants(module)
    dependent = {
        name
        for name, node in functions.items()
        if _reads_runner_variable(node, constants)
    }
    # Every pass can reveal another caller, so this runs to a fixed point.
    # The suite is a few dozen functions, so the cost is not worth bounding.
    changed = True
    while changed:
        changed = False
        for name, node in functions.items():
            if name not in dependent and _called_names(node) & dependent:
                dependent.add(name)
                changed = True
    return dependent


def test_the_behavioural_suite_skips_where_it_cannot_run() -> None:
    """Every test needing the runner must carry the guard that skips without it.

    The behavioural suite drives a real Molecule, so its tests are only
    runnable where the gate supplies the runner through
    ``MOLECULE_PROFILING_RUN``. ``make test`` does not, and must stay green
    there; a test that takes a run-dependent fixture without the guard is
    collected and then errors on setup instead of skipping, so the Podman-free
    gate goes red for a run it was never asked to make.

    Dependency is read from the suite rather than from a list of fixture names
    kept here: a hand-maintained list would go stale the moment a fixture is
    renamed, which is the same silent failure this test exists to catch.
    """
    module = _behaviour_module()
    dependent = _runner_dependent_names(module)
    assert {"profiled_run", "failed_run"} <= dependent, (
        "the suite's run fixtures must be recognised as needing the real "
        f"runner; the functions found were {sorted(dependent)}"
    )
    tests = [
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    ]
    needs_runner = [
        node
        for node in tests
        if {argument.arg for argument in node.args.args} & dependent
    ]
    unguarded = [
        node.name
        for node in needs_runner
        if "profiling_runner" not in _decorator_names(node)
    ]

    assert needs_runner, "the suite must take a run-dependent fixture somewhere"
    assert not unguarded, (
        "a test that needs the real Molecule run must be decorated with "
        "@profiling_runner so it skips where the gate has none; these are "
        f"not: {unguarded}"
    )
