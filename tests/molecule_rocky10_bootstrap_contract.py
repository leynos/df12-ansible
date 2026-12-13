"""Discovery and validation for the shared Rocky 10 repository bootstrap.

The Rocky 10 container image configures its repositories with ``mirrorlist=``
URLs. When the upstream Rocky mirrorlist transiently returns no BaseOS URLs,
DNF fails before package resolution and the affected Molecule scenarios flake.
Each DNF-using Rocky 10 ``prepare.yml`` therefore includes one collection-
resolved support role before its first DNF transaction.

Affected fixtures are discovered from the working tree rather than listed, so a
new Rocky 10 scenario is covered the moment it runs DNF. The logic lives here
rather than in the test module so the contract can be exercised against a
synthetic fixture tree without mutating repository fixtures, and so neither
module outgrows the repository's module-size limit.
"""

import collections.abc as cabc
import typing as typ
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
PREPARE_GLOB = "ansible/**/molecule/rocky10/prepare.yml"
COLLECTIONS_ROOT = REPO_ROOT / "ansible/ansible_collections"

SHARED_TASKS_FILE = (
    "ansible/ansible_collections/df12/agent_configs/roles/"
    "molecule_support/tasks/rocky10_repo_bootstrap.yml"
)
BOOTSTRAP_TASK_NAME = "Bootstrap Rocky repos"
BOOTSTRAP_ROLE = "df12.agent_configs.molecule_support"
BOOTSTRAP_TASKS_FROM = "rocky10_repo_bootstrap"
DNF_MODULE = "ansible.builtin.dnf"
INCLUDE_ROLE_MODULE = "ansible.builtin.include_role"


NESTED_TASK_KEYS = ("block", "rescue", "always")


def _task_mappings(tasks: object) -> cabc.Iterator[dict[str, object]]:
    """Yield the mapping entries of a YAML task list.

    Parameters
    ----------
    tasks
        A task list loaded from a playbook, or any non-list placeholder.

    Yields
    ------
    dict[str, object]
        Each mapping entry, in document order. A non-list value yields
        nothing and non-mapping entries are skipped, so a malformed fixture
        degrades to "no tasks" rather than raising.
    """
    if not isinstance(tasks, list):
        return
    for entry in typ.cast("list[object]", tasks):
        if isinstance(entry, dict):
            yield typ.cast("dict[str, object]", entry)


def _nested_task_sections(task: dict[str, object]) -> tuple[list[object], ...]:
    """Return a task's list-valued ``block``, ``rescue`` and ``always`` sections.

    Parameters
    ----------
    task
        Task mapping to inspect.

    Returns
    -------
    tuple[list[object], ...]
        Each list-valued nested section, in the order the keys are declared
        in :data:`NESTED_TASK_KEYS`. Empty for an ordinary leaf task.
    """
    return tuple(
        typ.cast("list[object]", section)
        for section in (task.get(key) for key in NESTED_TASK_KEYS)
        if isinstance(section, list)
    )


def _flatten_tasks(tasks: object) -> cabc.Iterator[dict[str, object]]:
    """Yield leaf tasks in lexical order from nested task sections.

    Yields
    ------
    dict[str, object]
        Each leaf task mapping.
    """
    for task in _task_mappings(tasks):
        nested_sections = _nested_task_sections(task)
        if not nested_sections:
            yield task
            continue
        for section in nested_sections:
            yield from _flatten_tasks(section)


def play_tasks(path: Path) -> list[dict[str, object]]:
    """Return every leaf task of a prepare playbook in lexical order.

    Parameters
    ----------
    path
        Playbook to parse.

    Returns
    -------
    list[dict[str, object]]
        Flattened ``pre_tasks`` then ``tasks`` across all plays, in the order
        the keys are declared. See :func:`_play_tasks_with_guards` for why
        that lexical order is not Ansible's execution order.
    """
    return [task for task, _guard in _play_tasks_with_guards(path)]


def _yaml_list(path: Path) -> list[object]:
    """Return a YAML document's top-level list, or an empty list.

    Returns
    -------
    list[object]
        The parsed sequence, or an empty list when the document is not a
        sequence. Parser errors propagate.
    """
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, list):
        return []
    return typ.cast("list[object]", document)


def _play_task_sections(play: dict[str, object]) -> tuple[object, object]:
    """Return a play's task-bearing sections in declaration order.

    Returns
    -------
    tuple[object, object]
        ``pre_tasks`` then ``tasks``, unvalidated: ``_task_mappings``
        discards anything that is not a list of mappings.
    """
    return play.get("pre_tasks"), play.get("tasks")


def _extend_guarded_tasks(
    collected: list[tuple[dict[str, object], int]],
    tasks: object,
) -> None:
    """Append one section's leaves, each paired with its guarding index.

    Extends *collected* in place; *tasks* may be any value
    ``_task_mappings`` will discard.
    """
    for top_level in _task_mappings(tasks):
        guard_index = len(collected)
        collected.extend((leaf, guard_index) for leaf in _flatten_tasks([top_level]))


def _play_tasks_with_guards(path: Path) -> list[tuple[dict[str, object], int]]:
    """Return each leaf task paired with its enclosing task's start index.

    Parameters
    ----------
    path
        Playbook to parse.

    Returns
    -------
    list[tuple[dict[str, object], int]]
        Each flattened leaf task and the flattened index at which its
        outermost top-level task begins. A top-level leaf guards itself.
        Ansible can enter a ``block`` and fail before reaching a task declared
        inside it, then run ``rescue``; and ``always`` runs regardless. So a
        bootstrap nested in the same construct as a DNF task is not
        guaranteed to have run first, and the construct's start is the only
        position that is.
    """
    collected: list[tuple[dict[str, object], int]] = []
    for play in _task_mappings(_yaml_list(path)):
        for section in _play_task_sections(play):
            _extend_guarded_tasks(collected, section)
    return collected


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


def discover_dnf_using_fixtures(root: Path) -> list[Path]:
    """Return the Rocky 10 prepare playbooks that run a DNF transaction.

    Parameters
    ----------
    root
        Directory to search, normally the repository root.

    Returns
    -------
    list[Path]
        Playbooks containing at least one ``ansible.builtin.dnf`` task.
    """
    return [
        path
        for path in discover_rocky10_prepare_files(root)
        if any(DNF_MODULE in task for task in play_tasks(path))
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
    guarded = _play_tasks_with_guards(path)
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

    dnf_guards = [guard for task, guard in guarded if DNF_MODULE in task]
    if not dnf_guards:
        problems.append(f"must run at least one {DNF_MODULE} task")
    elif bootstrap_index >= dnf_guards[0]:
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
