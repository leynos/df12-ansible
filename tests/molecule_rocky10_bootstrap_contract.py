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

from pathlib import Path

from molecule_dnf_tasks import runs_dnf
from molecule_playbook_order import (
    playbooks_before_prepare,
    prepare_playbook,
    scenario_playbooks,
)
from molecule_playbook_tasks import (
    ROLE_IMPORT,
    play_tasks_with_guards,
    role_tasks,
)
from molecule_unconditional_tasks import unconditional_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
SCENARIO_GLOB = "ansible/**/molecule/rocky10*"
COLLECTIONS_ROOT = "ansible/ansible_collections"
PREPARE_FILE = "prepare.yml"

BOOTSTRAP_TASK_NAME = "Bootstrap Rocky repos"
BOOTSTRAP_ROLE = "df12.agent_configs.molecule_support"
BOOTSTRAP_TASKS_FROM = "rocky10_repo_bootstrap"
DNF_MODULE = "ansible.builtin.dnf"
INCLUDE_ROLE_MODULE = "ansible.builtin.include_role"
ROLE_MODULES = (INCLUDE_ROLE_MODULE, ROLE_IMPORT, "include_role", "import_role")


type Task = dict[str, object]


def discover_rocky10_scenarios(root: Path) -> list[Path]:
    """Return the directory of every Rocky 10 scenario beneath *root*.

    Parameters
    ----------
    root
        Directory to search, normally the repository root.

    Returns
    -------
    list[Path]
        One directory per scenario, sorted for deterministic parametrisation.
        A scenario holds ``molecule.yml``, ``prepare.yml`` or both.
    """
    return sorted(
        scenario
        for scenario in root.glob(SCENARIO_GLOB)
        if any((scenario / name).is_file() for name in ("molecule.yml", PREPARE_FILE))
    )


def _names_bootstrap(task: dict[str, object]) -> bool:
    """Return whether *task* names the bootstrap, in a valid form or not.

    Returns
    -------
    bool
        True for any role module given the role and the task file, whatever
        else it is given.
    """
    given = (str((task[m], task.get("args"))) for m in ROLE_MODULES if m in task)
    return any(BOOTSTRAP_ROLE in s and BOOTSTRAP_TASKS_FROM in s for s in given)


def _tasks_of_playbooks(playbooks: list[Path]) -> list[Task]:
    """Return every task of *playbooks*, in order.

    Returns
    -------
    list[dict[str, object]]
        The leaf tasks, with handlers and listed roles among them.
    """
    return [
        task
        for playbook in playbooks
        for task, _guard in play_tasks_with_guards(playbook)
    ]


def _role_directory(scenario: Path) -> Path:
    """Return the role that a scenario tests, which is its Molecule project.

    Returns
    -------
    pathlib.Path
        The directory above ``molecule/<scenario>``.
    """
    return scenario.parents[1]


def discover_dnf_using_scenarios(root: Path) -> list[Path]:
    """Return the Rocky 10 scenarios that the contract holds to the bootstrap.

    Parameters
    ----------
    root
        Directory to search, normally the repository root.

    Returns
    -------
    list[Path]
        The directory of each scenario where DNF is run by one of its
        playbooks, by a file they import or include, or by the role under
        test. A variable that could skip the task is not evaluated. A scenario
        that names the bootstrap is returned too: it declares DNF that cannot
        be seen here, and how it names it is for the contract to judge.
    """
    found = []
    for scenario in discover_rocky10_scenarios(root):
        # Read both, so that DNF in one does not hide a malformed file in the other.
        of_playbooks = _tasks_of_playbooks(scenario_playbooks(scenario))
        of_role = role_tasks(_role_directory(scenario))
        has_dnf = any(runs_dnf(task) for task in (*of_playbooks, *of_role))
        if has_dnf or any(_names_bootstrap(task) for task in of_playbooks):
            found.append(scenario)
    return found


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
        and no other option: ``apply`` could put a condition on its tasks,
        whether it stands beside them or in the task's ``args``.
    """
    return "args" not in task and task.get(INCLUDE_ROLE_MODULE) == {
        "name": BOOTSTRAP_ROLE,
        "tasks_from": BOOTSTRAP_TASKS_FROM,
    }


def _runs_unread_role(task: Task) -> bool:
    """Return whether *task* runs a role whose own tasks are not read.

    Returns
    -------
    bool
        True for every role but the bootstrap. Which role a name means, and
        what it runs, can depend on variables.
    """
    runs_role = any(module in task for module in ROLE_MODULES)
    return runs_role and not is_bootstrap_include(task)


def _runs_dnf_or_unread_role(task: Task) -> bool:
    """Return whether *task* must wait for the bootstrap.

    Returns
    -------
    bool
        True when it runs DNF, or a role that might.
    """
    return runs_dnf(task) or _runs_unread_role(task)


def _dnf_before_prepare(scenario: Path) -> list[str]:
    """Judge the playbooks that run before the scenario is prepared.

    Returns
    -------
    list[str]
        One diagnostic for each that runs DNF or a role.
    """
    return [
        f"{playbook.name} runs before prepare, so it must not run DNF or a role"
        for playbook in playbooks_before_prepare(scenario)
        if any(map(_runs_dnf_or_unread_role, _tasks_of_playbooks([playbook])))
    ]


def _another_prepare_playbook(scenario: Path) -> list[str]:
    """Judge which playbook prepares the scenario.

    Returns
    -------
    list[str]
        A diagnostic when ``molecule.yml`` names any but ``prepare.yml``.
    """
    used = prepare_playbook(scenario)
    if used.resolve() == (scenario / PREPARE_FILE).resolve():
        return []
    return [f"must prepare with {PREPARE_FILE}, not {used.name}"]


def _wrong_include_count(includes: list[int]) -> list[str]:
    """Judge how often the bootstrap is included.

    Returns
    -------
    list[str]
        A diagnostic for any number of *includes* but one.
    """
    if len(includes) == 1:
        return []
    return [
        (
            f"must include {BOOTSTRAP_ROLE} with tasks_from={BOOTSTRAP_TASKS_FROM} "
            f"exactly once, found {len(includes)}"
        )
    ]


def _wrong_include_name(include: Task) -> list[str]:
    """Judge the name of the task that includes the bootstrap.

    Returns
    -------
    list[str]
        A diagnostic for any name but the shared one.
    """
    name = include.get("name")
    if name == BOOTSTRAP_TASK_NAME:
        return []
    return [f"bootstrap include must be named {BOOTSTRAP_TASK_NAME!r}, got {name!r}"]


def _include_may_be_skipped(include: Task, prepare: Path) -> list[str]:
    """Judge whether every host is sure to run the bootstrap.

    Returns
    -------
    list[str]
        A diagnostic when something in *prepare* could skip *include*.
    """
    if include in unconditional_tasks(prepare):
        return []
    return [
        (
            "the bootstrap include must be an unconditional task of a play with "
            "hosts: all, outside any block and without a loop, run_once or a "
            "tag that is skipped, so that every host is sure to run it"
        )
    ]


def _include_after_dnf(position: int, guarded: list[tuple[Task, int]]) -> list[str]:
    """Judge the place of the bootstrap among the tasks of its playbook.

    Returns
    -------
    list[str]
        A diagnostic when the task guarding the first DNF transaction does not
        come after *position*. Without one, the role under test runs DNF, which
        is always after prepare.
    """
    guards = [guard for task, guard in guarded if _runs_dnf_or_unread_role(task)]
    if not guards or position < guards[0]:
        return []
    return [
        (
            "must include the repository bootstrap before the task guarding "
            f"its first DNF transaction or other role (bootstrap at {position}, "
            f"guarding task at {guards[0]})"
        )
    ]


def _prepare_violations(prepare: Path) -> list[str]:
    """Judge the bootstrap include of an existing prepare playbook.

    Returns
    -------
    list[str]
        The diagnostics of every rule about the include. Its name, certainty
        and place are judged only when there is exactly one.
    """
    guarded = play_tasks_with_guards(prepare)
    includes = [
        index for index, (task, _) in enumerate(guarded) if is_bootstrap_include(task)
    ]
    if miscounted := _wrong_include_count(includes):
        return miscounted
    position = includes[0]
    include = guarded[position][0]
    return [
        *_wrong_include_name(include),
        *_include_may_be_skipped(include, prepare),
        *_include_after_dnf(position, guarded),
    ]


def prepare_file(scenario: Path) -> Path | None:
    """Return the file in which a scenario must include the bootstrap.

    Parameters
    ----------
    scenario
        Scenario directory.

    Returns
    -------
    pathlib.Path | None
        ``prepare.yml``, or ``None`` when the scenario has no such file.
    """
    path = scenario / PREPARE_FILE
    return path if path.is_file() else None


def bootstrap_contract_violations(scenario: Path) -> list[str]:
    """Return the shared-bootstrap contract violations of one scenario.

    Parameters
    ----------
    scenario
        Directory of a DNF-using Rocky 10 scenario.

    Returns
    -------
    list[str]
        One diagnostic per violated rule; empty when the scenario satisfies
        the contract.
    """
    prepare = prepare_file(scenario)
    return [
        *_dnf_before_prepare(scenario),
        *_another_prepare_playbook(scenario),
        *(
            [f"must have a {PREPARE_FILE} that includes the bootstrap"]
            if prepare is None
            else _prepare_violations(prepare)
        ),
    ]


def expected_collections_root(root: Path, scenario: Path) -> str:
    """Return the workspace collections root a scenario must search first.

    Parameters
    ----------
    root
        Repository root that holds the collections.
    scenario
        Directory of a Rocky 10 scenario below *root*.

    Returns
    -------
    str
        The ``ANSIBLE_COLLECTIONS_PATH`` prefix that resolves this worktree's
        collections relative to the Molecule project directory.
    """
    collections = root / COLLECTIONS_ROOT
    relative = collections.relative_to(_role_directory(scenario), walk_up=True)
    return f"${{MOLECULE_PROJECT_DIRECTORY}}/{relative.as_posix()}"
