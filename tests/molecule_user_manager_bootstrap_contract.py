"""Discovery and validation for the shared systemd user-manager bootstrap.

A Molecule scenario declares that it needs a real systemd user manager by
setting ``molecule_support_user_manager_uid`` in its ``molecule.yml``
inventory. Such a scenario must start the manager through the shared
``df12.agent_configs.molecule_support`` ``user_manager_bootstrap`` tasks, so
the prerequisite checks, the command-level readiness proof, and the bounded
failure diagnostics live in one place instead of being restated per fixture.

Scenarios are discovered from the working tree, so a new scenario that
declares the capability is covered the moment it exists. The logic lives here,
apart from the tests, so the contract can run against synthetic trees under
``tmp_path`` and neither module outgrows the repository's module-size limit.
"""

import typing as typ
from pathlib import Path

import yaml
from molecule_playbook_tasks import play_tasks
from molecule_rocky10_bootstrap_contract import (
    BOOTSTRAP_ROLE,
    DNF_MODULE,
    INCLUDE_ROLE_MODULE,
    REPO_ROOT,
)

CAPABILITY_VARIABLE = "molecule_support_user_manager_uid"
MOLECULE_GLOB = "ansible/**/molecule/*/molecule.yml"
BOOTSTRAP_TASKS_FROM = "user_manager_bootstrap"
SHARED_TASKS_FILE = (
    "ansible/ansible_collections/df12/agent_configs/roles/"
    "molecule_support/tasks/user_manager_bootstrap.yml"
)
REPO_BOOTSTRAP_TASKS = "rocky10_repo_bootstrap"
SYSTEMD_MODULE = "ansible.builtin.systemd"
COMMAND_MODULE = "ansible.builtin.command"
FAIL_MODULE = "ansible.builtin.fail"
WAIT_FOR_MODULE = "ansible.builtin.wait_for"
GETENT_MODULE = "ansible.builtin.getent"
SCRIPT_MODULE = "ansible.builtin.script"
RUNTIME_DIRECTORY_PREFIX = "/run/user/"
PAM_WRITER = "relaxed_systemd_user_pam.py"


def _mapping(value: object) -> dict[str, object]:
    """Return *value* when it is a mapping, otherwise an empty mapping.

    Returns
    -------
    dict[str, object]
        *value* itself for a mapping, otherwise an empty mapping.
    """
    if isinstance(value, dict):
        return typ.cast("dict[str, object]", value)
    return {}


def declares_capability(molecule_yml: Path) -> bool:
    """Return whether a scenario's inventory declares the user-manager UID.

    Parameters
    ----------
    molecule_yml
        A scenario's ``molecule.yml``.

    Returns
    -------
    bool
        True when ``provisioner.inventory.group_vars.all`` sets
        ``molecule_support_user_manager_uid``.
    """
    document = _mapping(yaml.safe_load(molecule_yml.read_text(encoding="utf-8")))
    inventory = _mapping(_mapping(document.get("provisioner")).get("inventory"))
    group_all = _mapping(_mapping(inventory.get("group_vars")).get("all"))
    return CAPABILITY_VARIABLE in group_all


def discover_user_manager_scenarios(root: Path) -> list[Path]:
    """Return the ``molecule.yml`` of every scenario declaring the capability.

    Parameters
    ----------
    root
        Directory to search, normally the repository root.

    Returns
    -------
    list[Path]
        Matching scenario configurations, sorted for stable parametrisation.
    """
    return [
        path for path in sorted(root.glob(MOLECULE_GLOB)) if declares_capability(path)
    ]


def _includes_shared_bootstrap(task: dict[str, object]) -> bool:
    """Return whether *task* includes the shared user-manager bootstrap.

    Returns
    -------
    bool
        True for the shared ``include_role`` of the bootstrap tasks.
    """
    args = _mapping(task.get(INCLUDE_ROLE_MODULE))
    return (
        args.get("name") == BOOTSTRAP_ROLE
        and args.get("tasks_from") == BOOTSTRAP_TASKS_FROM
    )


def _starts_user_manager_inline(task: dict[str, object]) -> bool:
    """Return whether *task* starts a ``user@`` unit itself.

    Returns
    -------
    bool
        True when the task's systemd module names a ``user@`` unit.
    """
    return str(_mapping(task.get(SYSTEMD_MODULE)).get("name", "")).startswith("user@")


def _environment_uses_capability_uid(path: Path) -> bool:
    """Return whether every play's runtime directory follows the declared UID.

    Returns
    -------
    bool
        True when each play derives ``XDG_RUNTIME_DIR`` from the UID variable.
    """
    plays = yaml.safe_load(path.read_text(encoding="utf-8"))
    environments = [
        str(_mapping(_mapping(play).get("environment")).get("XDG_RUNTIME_DIR", ""))
        for play in typ.cast("list[object]", plays)
    ]
    return all(
        CAPABILITY_VARIABLE in value and RUNTIME_DIRECTORY_PREFIX in value
        for value in environments
    )


def scenario_violations(molecule_yml: Path) -> list[str]:
    """Return the contract violations for one capability-declaring scenario.

    Parameters
    ----------
    molecule_yml
        The scenario's ``molecule.yml``; sibling playbooks are read from the
        same directory.

    Returns
    -------
    list[str]
        One diagnostic per violated requirement; empty when compliant.
    """
    scenario = molecule_yml.parent
    prepare_tasks = play_tasks(scenario / "prepare.yml")
    problems: list[str] = []
    includes = sum(_includes_shared_bootstrap(task) for task in prepare_tasks)
    if includes != 1:
        problems.append(
            f"prepare.yml must include {BOOTSTRAP_ROLE} with "
            f"tasks_from={BOOTSTRAP_TASKS_FROM} exactly once, found {includes}"
        )
    if any(_starts_user_manager_inline(task) for task in prepare_tasks):
        problems.append("prepare.yml must not start a user@ unit outside the bootstrap")
    problems.extend(
        f"{name} must derive XDG_RUNTIME_DIR from {CAPABILITY_VARIABLE}"
        for name in ("converge.yml", "verify.yml")
        if not _environment_uses_capability_uid(scenario / name)
    )
    return problems


def _is_single_block_rescue(tasks: object) -> bool:
    """Return whether *tasks* is one task carrying a block and a rescue.

    Returns
    -------
    bool
        True for a one-entry list whose task has both sections.
    """
    if not isinstance(tasks, list) or len(tasks) != 1:
        return False
    return {"block", "rescue"} <= set(_mapping(tasks[0]))


def load_shared_block(root: Path = REPO_ROOT) -> dict[str, object]:
    """Return the shared bootstrap's single block task.

    Parameters
    ----------
    root
        Directory holding the shared task file.

    Returns
    -------
    dict[str, object]
        The top-level task carrying ``block`` and ``rescue``.

    Raises
    ------
    ValueError
        Raised when the file is not one task with a block and a rescue.
    """
    tasks = yaml.safe_load((root / SHARED_TASKS_FILE).read_text(encoding="utf-8"))
    if not _is_single_block_rescue(tasks):
        message = f"{SHARED_TASKS_FILE} must be one task with a block and a rescue"
        raise ValueError(message)
    return typ.cast("dict[str, object]", tasks[0])


def _modules(tasks: object) -> list[str]:
    """Return each task's module key, in order, skipping task keywords.

    Returns
    -------
    list[str]
        The module key of each task, in order.
    """
    keywords = {"name", "register", "changed_when", "failed_when", "environment"}
    keywords |= {"loop", "loop_control", "vars", "when", "become"}
    return [
        next(key for key in _mapping(task) if key not in keywords)
        for task in typ.cast("list[object]", tasks)
    ]


def _systemd_start_problems(block: list[object]) -> list[str]:
    """Return faults in the three systemd tasks that start logind and the manager.

    Returns
    -------
    list[str]
        One diagnostic per fault; empty when logind is unmasked and started
        before the user manager.
    """
    unmask, start_logind = (
        _mapping(_mapping(task).get(SYSTEMD_MODULE)) for task in block[:2]
    )
    start_manager = _mapping(_mapping(block[3]).get(SYSTEMD_MODULE))
    if unmask.get("masked") is not False or start_logind.get("state") != "started":
        return ["logind must be unmasked, then started, before the user manager"]
    if not str(start_manager.get("name", "")).startswith("{{ molecule_support_user"):
        return ["the user manager must start after the PAM overlay"]
    return []


def _probe_problems(probe: dict[str, object]) -> list[str]:
    """Return faults in the readiness probe task.

    Returns
    -------
    list[str]
        One diagnostic per fault; empty when readiness is proved through
        ``systemctl --user`` with the matching runtime directory.
    """
    argv = _mapping(probe.get(COMMAND_MODULE)).get("argv")
    if not isinstance(argv, list) or "--user" not in argv:
        return ["readiness must be proved through systemctl --user"]
    if "XDG_RUNTIME_DIR" not in _mapping(probe.get("environment")):
        return ["readiness must set the matching XDG_RUNTIME_DIR"]
    return []


def _pam_override_problems(block: list[object]) -> list[str]:
    """Require one PAM overlay between the logind start and the manager start.

    Returns
    -------
    list[str]
        One diagnostic per fault; empty when the overlay is present exactly
        once, after logind starts and before the user manager.
    """
    indexes = [
        index
        for index, task in enumerate(block)
        if SCRIPT_MODULE in _mapping(task)
        and PAM_WRITER
        in str(_mapping(_mapping(task).get(SCRIPT_MODULE)).get("cmd", ""))
    ]
    if indexes != [2]:
        return [
            (
                "the block must write the systemd-user PAM overlay exactly "
                f"once, after logind starts and before the manager; found "
                f"indexes {indexes}"
            )
        ]
    return []


def _block_ordering_problems(block: list[object]) -> list[str]:
    """Return ordering faults in the bootstrap's block section.

    Returns
    -------
    list[str]
        One diagnostic per ordering fault; empty when the block is sound.
    """
    # The non-root path resolves the account and enables linger between the
    # start and the wait, then probes as that user; root keeps its own probe.
    expected = [
        SYSTEMD_MODULE,
        SYSTEMD_MODULE,
        SCRIPT_MODULE,
        SYSTEMD_MODULE,
        GETENT_MODULE,
        COMMAND_MODULE,
        WAIT_FOR_MODULE,
        COMMAND_MODULE,
        COMMAND_MODULE,
    ]
    modules = _modules(block)
    if modules != expected:
        order = (
            "unmask and start logind, write the PAM overlay, start the manager, "
            "resolve the account, enable linger, wait, probe as root, probe as "
            "the user"
        )
        return [f"block must {order}; got {modules}"]
    return (
        _systemd_start_problems(block)
        or _pam_override_problems(block)
        or [
            problem
            for probe in (block[7], block[8])
            for problem in _probe_problems(_mapping(probe))
        ]
    )


def _rescue_problems(rescue: list[object]) -> list[str]:
    """Return faults in how the rescue section propagates the failure.

    Returns
    -------
    list[str]
        One diagnostic per propagation fault; empty when the rescue is sound.
    """
    modules = _modules(rescue)
    if not modules or modules[-1] != FAIL_MODULE:
        return ["rescue must end by failing with the original error"]
    if COMMAND_MODULE not in modules:
        return ["diagnostics must be collected before the original error is raised"]
    message = str(_mapping(_mapping(rescue[-1]).get(FAIL_MODULE)).get("msg", ""))
    if "molecule_support_original_failure" not in message:
        return ["the final failure must carry the remembered original error"]
    return []


def shared_task_violations(block_task: dict[str, object]) -> list[str]:
    """Return contract violations for the shared bootstrap's structure.

    Parameters
    ----------
    block_task
        The task returned by :func:`load_shared_block`.

    Returns
    -------
    list[str]
        One diagnostic per violated requirement; empty when compliant.
    """
    problems = _block_ordering_problems(typ.cast("list[object]", block_task["block"]))
    problems.extend(_rescue_problems(typ.cast("list[object]", block_task["rescue"])))
    text = yaml.safe_dump(block_task)
    if "ignore_errors" in text:
        problems.append("the bootstrap must not hide failures with ignore_errors")
    if DNF_MODULE in text and REPO_BOOTSTRAP_TASKS not in text:
        problems.append("a DNF transaction needs the repository bootstrap first")
    return problems
