"""Discovery and validation for the shared Rocky 10 repository bootstrap.

The Rocky 10 container image configures its repositories with ``mirrorlist=``
URLs. When the upstream Rocky mirrorlist transiently returns no BaseOS URLs,
DNF fails before package resolution and the affected Molecule scenarios flake.
The ``prepare.yml`` of each Rocky 10 scenario that runs DNF therefore includes
one collection-resolved support role before its first DNF transaction. The
transaction may be in that playbook, in one it imports, or in the role under
test.

Affected fixtures are discovered from the working tree rather than listed, so a
new Rocky 10 scenario is covered the moment it runs DNF. The logic lives here
rather than in the test module so the contract can be exercised against a
synthetic fixture tree without mutating repository fixtures, and so neither
module outgrows the repository's module-size limit.
"""

import typing as typ
from pathlib import Path

import yaml
from molecule_playbook_tasks import (
    play_tasks,
    play_tasks_with_guards,
    role_tasks,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PREPARE_GLOB = "ansible/**/molecule/rocky10*/prepare.yml"
COLLECTIONS_ROOT = REPO_ROOT / "ansible/ansible_collections"

SHARED_TASKS_FILE = (
    "ansible/ansible_collections/df12/agent_configs/roles/"
    "molecule_support/tasks/rocky10_repo_bootstrap.yml"
)
BOOTSTRAP_TASK_NAME = "Bootstrap Rocky repos"
BOOTSTRAP_ROLE = "df12.agent_configs.molecule_support"
BOOTSTRAP_TASKS_FROM = "rocky10_repo_bootstrap"
DNF_MODULE = "ansible.builtin.dnf"
# ``package`` resolves to DNF on Rocky Linux.
DNF_MODULES = (DNF_MODULE, "ansible.builtin.package", "dnf", "package")
INCLUDE_ROLE_MODULE = "ansible.builtin.include_role"


def discover_rocky10_prepare_files(root: Path) -> list[Path]:
    """Return every Rocky 10 Molecule prepare playbook beneath *root*.

    Parameters
    ----------
    root
        Directory to search, normally the repository root.

    Returns
    -------
    list[Path]
        Matching playbooks, sorted for deterministic parametrisation.
    """
    return sorted(root.glob(PREPARE_GLOB))


def _runs_dnf(task: dict[str, object]) -> bool:
    """Return whether *task* calls a module that runs DNF on Rocky Linux.

    Returns
    -------
    bool
        True for any of :data:`DNF_MODULES`.
    """
    return any(module in task for module in DNF_MODULES)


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
        Playbooks where one of :data:`DNF_MODULES` is called by the playbook,
        by one it imports, or by the role under test.
    """
    return [
        path
        for path in discover_rocky10_prepare_files(root)
        if any(_runs_dnf(task) for task in play_tasks(path)) or _role_runs_dnf(path)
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
        True when the task includes the shared role with the shared task file.
    """
    args = task.get(INCLUDE_ROLE_MODULE)
    if not isinstance(args, dict):
        return False
    mapping = typ.cast("dict[str, object]", args)
    return (
        mapping.get("name") == BOOTSTRAP_ROLE
        and mapping.get("tasks_from") == BOOTSTRAP_TASKS_FROM
    )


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
    guarded = play_tasks_with_guards(path)
    tasks = [task for task, _guard in guarded]
    problems: list[str] = []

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

    dnf_guards = [guard for task, guard in guarded if _runs_dnf(task)]
    # Without one, the role under test runs DNF, which is always after prepare.
    if dnf_guards and bootstrap_index >= dnf_guards[0]:
        problems.append(
            "must include the repository bootstrap before the task guarding "
            f"its first DNF transaction (bootstrap at {bootstrap_index}, "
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
