"""Discovery and validation for the shared Rocky 10 repository bootstrap.

The Rocky 10 container image configures its repositories with ``mirrorlist=``
URLs. When the upstream Rocky mirrorlist transiently returns no BaseOS URLs,
DNF fails before package resolution and the affected Molecule scenarios flake.
The ``prepare.yml`` of each Rocky 10 scenario that runs DNF therefore includes
one collection-resolved support role before its first DNF transaction. The
transaction may be a module or a command, in any playbook of the scenario, in a
file that one of them imports or includes, or in the role under test.

Affected fixtures are discovered from the working tree rather than listed, so a
new Rocky 10 scenario is covered the moment it runs DNF. The logic lives here
rather than in the test module so the contract can be exercised against a
synthetic fixture tree without mutating repository fixtures, and so neither
module outgrows the repository's module-size limit.
"""

import re
import typing as typ
from pathlib import Path

import yaml
from molecule_playbook_order import (
    playbooks_before_prepare,
    prepare_playbook,
    scenario_playbooks,
)
from molecule_playbook_tasks import (
    ROLE_IMPORT,
    play_tasks_with_guards,
    role_tasks,
    unconditional_tasks,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIO_GLOB = "ansible/**/molecule/rocky10*"
COLLECTIONS_ROOT = REPO_ROOT / "ansible/ansible_collections"

SHARED_TASKS_FILE = (
    "ansible/ansible_collections/df12/agent_configs/roles/"
    "molecule_support/tasks/rocky10_repo_bootstrap.yml"
)
BOOTSTRAP_TASK_NAME = "Bootstrap Rocky repos"
BOOTSTRAP_ROLE = "df12.agent_configs.molecule_support"
BOOTSTRAP_TASKS_FROM = "rocky10_repo_bootstrap"
DNF_MODULE = "ansible.builtin.dnf"
# ``yum`` and ``package`` resolve to DNF on Rocky Linux.
_PREFIXES = ("ansible.builtin.", "ansible.legacy.", "")
DNF_MODULES = tuple(
    prefix + name for prefix in _PREFIXES for name in ("dnf", "dnf5", "yum", "package")
)
COMMAND_MODULES = tuple(
    prefix + name for prefix in _PREFIXES for name in ("command", "shell", "raw")
)
# The program's own name, and not a path or a package that contains it.
_DNF_PROGRAM = re.compile(
    r"(?<![\w./-])(?:(?:/usr)?/bin/)?(?:dnf|yum|microdnf)(?![\w./-])"
)
INCLUDE_ROLE_MODULE = "ansible.builtin.include_role"
ROLE_MODULES = (INCLUDE_ROLE_MODULE, ROLE_IMPORT, "include_role", "import_role")


def discover_rocky10_prepare_files(root: Path) -> list[Path]:
    """Return the prepare playbook of every Rocky 10 scenario beneath *root*.

    Parameters
    ----------
    root
        Directory to search, normally the repository root.

    Returns
    -------
    list[Path]
        One path per scenario, sorted for deterministic parametrisation. The
        file itself is absent when a scenario has no prepare playbook.
    """
    return sorted(
        scenario / "prepare.yml"
        for scenario in root.glob(SCENARIO_GLOB)
        if any((scenario / name).is_file() for name in ("molecule.yml", "prepare.yml"))
    )


def _command_runs_dnf(task: dict[str, object]) -> bool:
    """Return whether *task* is a command that names a DNF program.

    Returns
    -------
    bool
        True wherever the name stands in the command, since a shell line may
        hold several commands.
    """
    return any(
        _DNF_PROGRAM.search(word)
        for module in COMMAND_MODULES
        if module in task
        for source in (task[module], task.get("args"))
        for word in _command_words(source)
    )


def _command_words(source: object) -> list[str]:
    """Return the text of a command given as a string, ``cmd`` or ``argv``.

    Returns
    -------
    list[str]
        The strings to search; empty for anything else.
    """
    match source:
        case str():
            return [source]
        case {"argv": [*words]}:
            return [str(word) for word in words]
        case {"cmd": command}:
            return [str(command)]
        case _:
            return []


def _runs_dnf(task: dict[str, object]) -> bool:
    """Return whether *task* runs DNF on Rocky Linux.

    Returns
    -------
    bool
        True for any of :data:`DNF_MODULES`, and for a command that names the
        program.
    """
    return any(module in task for module in DNF_MODULES) or _command_runs_dnf(task)


def _scenario_runs_dnf(prepare_path: Path) -> bool:
    """Return whether any playbook of the scenario runs DNF.

    Returns
    -------
    bool
        True also when one includes the bootstrap, which declares DNF that
        cannot be seen here.
    """
    return any(
        _runs_dnf(task) or is_bootstrap_include(task)
        for playbook in scenario_playbooks(prepare_path.parent)
        for task, _guard in play_tasks_with_guards(playbook)
    )


def _role_runs_dnf(prepare_path: Path) -> bool:
    """Return whether the role that a scenario tests holds a DNF task.

    Returns
    -------
    bool
        True even when a variable could skip the task, since the scenario's
        variables are not evaluated here.
    """
    return any(_runs_dnf(task) for task in role_tasks(prepare_path.parents[2]))


def discover_dnf_using_fixtures(root: Path) -> list[Path]:
    """Return the prepare playbooks of the Rocky 10 scenarios that run DNF.

    Parameters
    ----------
    root
        Directory to search, normally the repository root.

    Returns
    -------
    list[Path]
        The prepare playbook of each scenario where DNF is run by one of its
        playbooks, by a file they import or include, or by the role under
        test, and of each that includes the bootstrap without visible DNF.
    """
    return [
        path
        for path in discover_rocky10_prepare_files(root)
        if _scenario_runs_dnf(path) or _role_runs_dnf(path)
    ]


def is_bootstrap_include(task: dict[str, object]) -> bool:
    """Return whether *task* includes the shared bootstrap role task file.

    Parameters
    ----------
    task
        Task mapping to inspect.

    Returns
    -------
    bool
        True when the task includes the shared role with the shared task file
        and no other option: ``apply`` could put a condition on its tasks.
    """
    return task.get(INCLUDE_ROLE_MODULE) == {
        "name": BOOTSTRAP_ROLE,
        "tasks_from": BOOTSTRAP_TASKS_FROM,
    }


def _could_run_dnf(task: dict[str, object]) -> bool:
    """Return whether *task* runs DNF, or a role whose tasks are not read.

    Returns
    -------
    bool
        True for every role but the bootstrap. Which role a name means, and
        what it runs, can depend on variables.
    """
    runs_role = any(module in task for module in ROLE_MODULES)
    return _runs_dnf(task) or (runs_role and not is_bootstrap_include(task))


def bootstrap_contract_violations(path: Path) -> list[str]:
    """Return the shared-bootstrap contract violations for one fixture.

    Parameters
    ----------
    path
        A DNF-using Rocky 10 prepare playbook.

    Returns
    -------
    list[str]
        One diagnostic per violated requirement; empty when the fixture
        satisfies the contract.
    """
    guarded = play_tasks_with_guards(path) if path.is_file() else []
    tasks = [task for task, _guard in guarded]
    problems = [
        f"{playbook.name} runs before prepare, so it must not run DNF or a role"
        for playbook in playbooks_before_prepare(path.parent)
        if any(_could_run_dnf(task) for task, _ in play_tasks_with_guards(playbook))
    ]

    prepared_with = prepare_playbook(path.parent)
    if prepared_with.resolve() != path.resolve():
        problems.append(f"must prepare with {path.name}, not {prepared_with.name}")

    include_indexes = [
        index for index, task in enumerate(tasks) if is_bootstrap_include(task)
    ]
    if len(include_indexes) != 1:
        problems.append(
            f"must include {BOOTSTRAP_ROLE} with tasks_from={BOOTSTRAP_TASKS_FROM} "
            f"exactly once, found {len(include_indexes)}"
        )
        return problems

    bootstrap_index = include_indexes[0]
    if tasks[bootstrap_index].get("name") != BOOTSTRAP_TASK_NAME:
        problems.append(
            f"bootstrap include must be named {BOOTSTRAP_TASK_NAME!r}, got "
            f"{tasks[bootstrap_index].get('name')!r}"
        )

    if tasks[bootstrap_index] not in unconditional_tasks(path):
        problems.append(
            "the bootstrap include must be an unconditional task of a play with "
            "hosts: all, outside any block and without a loop, run_once or the "
            "never tag, so that every host is sure to run it"
        )

    dnf_guards = [guard for task, guard in guarded if _could_run_dnf(task)]
    # Without one, the role under test runs DNF, which is always after prepare.
    if dnf_guards and bootstrap_index >= dnf_guards[0]:
        problems.append(
            "must include the repository bootstrap before the task guarding "
            f"its first DNF transaction or other role (bootstrap at {bootstrap_index}, "
            f"guarding task at {dnf_guards[0]})"
        )
    return problems


def expected_collections_root(prepare_path: Path) -> str:
    """Return the workspace collections root a fixture must search first.

    Parameters
    ----------
    prepare_path
        A Rocky 10 prepare playbook inside a Molecule scenario directory.

    Returns
    -------
    str
        The ``ANSIBLE_COLLECTIONS_PATH`` prefix that resolves this worktree's
        collections relative to the Molecule project directory.
    """
    project_directory = prepare_path.parents[2]
    relative = COLLECTIONS_ROOT.relative_to(project_directory, walk_up=True)
    return f"${{MOLECULE_PROJECT_DIRECTORY}}/{relative.as_posix()}"


def load_shared_tasks() -> list[dict[str, object]]:
    """Return the task list from the collection support role.

    Returns
    -------
    list[dict[str, object]]
        The shared bootstrap tasks.

    Raises
    ------
    ValueError
        Raised when the shared task file is empty or not a task list.
    """
    tasks = yaml.safe_load((REPO_ROOT / SHARED_TASKS_FILE).read_text(encoding="utf-8"))
    if not isinstance(tasks, list) or not tasks:
        message = f"{SHARED_TASKS_FILE} must define a non-empty task list"
        raise ValueError(message)
    return typ.cast("list[dict[str, object]]", tasks)


def module_args(task: dict[str, object], module: str) -> dict[str, object]:
    """Return *task*'s argument mapping for *module*, asserting it is present.

    Parameters
    ----------
    task
        Task mapping to inspect.
    module
        Fully-qualified module name.

    Returns
    -------
    dict[str, object]
        The module's argument mapping.

    Raises
    ------
    TypeError
        Raised when the task does not use the requested module.
    """
    args = task.get(module)
    if not isinstance(args, dict):
        message = f"{SHARED_TASKS_FILE} task {task.get('name')!r} must use {module}"
        raise TypeError(message)
    return typ.cast("dict[str, object]", args)


REWRITE_MODULE = "df12.agent_configs.molecule_rocky_repo_rewrite"


def rewrite_task() -> dict[str, object]:
    """Return the shared bootstrap's single repository-rewrite task.

    Returns
    -------
    dict[str, object]
        The task that calls the batched rewrite module.

    Raises
    ------
    ValueError
        Raised when the shared task file does not hold exactly one such task.
    """
    tasks = [task for task in load_shared_tasks() if REWRITE_MODULE in task]
    if len(tasks) != 1:
        message = f"{SHARED_TASKS_FILE} must call {REWRITE_MODULE} exactly once"
        raise ValueError(message)
    return tasks[0]


def bootstrap_replacements() -> list[tuple[str, str]]:
    """Return the shared bootstrap's ``(regexp, replace)`` pairs.

    Returns
    -------
    list[tuple[str, str]]
        Every substitution the shared task file applies, in order.

    Raises
    ------
    TypeError
        Raised when the task does not pass a list of substitutions.
    """
    substitutions = module_args(rewrite_task(), REWRITE_MODULE).get("substitutions")
    if not isinstance(substitutions, list):
        message = f"{SHARED_TASKS_FILE} must pass a list of substitutions"
        raise TypeError(message)
    return [
        (str(item["regexp"]), str(item["replace"]))
        for item in typ.cast("list[dict[str, object]]", substitutions)
    ]
