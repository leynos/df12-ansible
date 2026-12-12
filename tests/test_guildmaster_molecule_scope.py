"""Contracts for guildmaster activation and negative-path Molecule coverage."""

import typing as typ
from pathlib import Path

from test_yaml_task_utils import (
    find_yaml_task,
    iter_yaml_tasks,
    load_yaml_tasks,
    play_tasks,
    task_module,
)

VERIFY_PLAYBOOK = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/buildlimits/roles/guildmaster/molecule/rocky10/verify.yml"
)
SIMULATED_CASE = VERIFY_PLAYBOOK.parent / "tasks/simulated_verification.yml"
SIMULATED_CASE_INCLUDE = "tasks/simulated_verification.yml"


def test_runtime_verification_waits_for_actual_deployment() -> None:
    """A dry run cannot verify a daemon capacity it has not applied."""
    activate = VERIFY_PLAYBOOK.parents[2] / "tasks/activate.yml"
    verification = find_yaml_task(load_yaml_tasks(activate), "Verify the running pool")
    assert verification.get("when") == "not ansible_check_mode", (
        "a dry run must not verify service changes it has not applied"
    )


def test_no_cuse_verifier_disables_kernel_module_repair() -> None:
    """The refusal check must not repair the missing module before testing it."""
    activation = find_yaml_task(play_tasks(VERIFY_PLAYBOOK), "Converge with activation")
    variables = activation.get("vars")
    assert isinstance(variables, dict), (
        "the verifier must declare its activation policy"
    )
    assert variables.get("guildmaster_activate") is True, (
        "the negative check must exercise real role activation"
    )
    assert variables.get("guildmaster_manage_kernel_modules") is False, (
        "the no-CUSE check must preserve the missing-module condition"
    )


def test_missing_cuse_fixture_controls_only_its_negative_probe() -> None:
    """Keep module-absence refusal independent of the test host's kernel."""
    tasks = play_tasks(VERIFY_PLAYBOOK)
    negative = find_yaml_task(tasks, "Try to activate a pool without CUSE")
    activation = find_yaml_task(tasks, "Converge with activation")
    block = negative.get("block")
    assert isinstance(block, list) and block[0] == activation, (
        "the negative case must activate the role under the controlled probe"
    )
    include = task_module(activation, "ansible.builtin.include_role")
    apply = include.get("apply")
    assert isinstance(apply, dict), "the scoped role call must declare apply"
    environment = apply.get("environment")
    assert isinstance(environment, dict), "the scoped role call needs an environment"
    path = environment.get("PATH")
    assert isinstance(path, str) and path.startswith(
        "{{ guildmaster_verify_probe_directory.path }}:"
    ), "only the negative role invocation must use the owned probe"
    variables = activation.get("vars")
    assert isinstance(variables, dict), "the negative call must declare its policy"
    assert variables.get("guildmaster_manage_kernel_modules") is False, (
        "the module-absence fixture must never install real kernel packages"
    )
    cleanup = find_yaml_task(tasks, "Remove the container-owned missing-module probe")
    always = negative.get("always")
    assert isinstance(always, list) and cleanup in always, (
        "the probe cleanup must run even after an activation failure"
    )
    assert task_module(cleanup, "ansible.builtin.file").get("state") == "absent", (
        "the owned probe must be removed after success or refusal"
    )
    refusal = find_yaml_task(
        tasks, "Require activation to refuse without the cuse module"
    )
    conditions = task_module(refusal, "ansible.builtin.assert").get("that")
    assert isinstance(conditions, list), "the refusal must assert an outcome"
    assert "'no cuse module' in guildmaster_verify_refusal" in conditions, (
        "a generic service dependency failure must not replace the expected refusal"
    )


def _sub_tasks(task: dict[str, object], key: str) -> list[dict[str, object]]:
    """Return one of a parsed task's sub-lists as typed tasks.

    Parameters
    ----------
    task : dict[str, object]
        A parsed Ansible task.
    key : str
        The sub-list to read: ``block``, ``rescue`` or ``always``.

    Returns
    -------
    list[dict[str, object]]
        A copy of the sub-list's tasks, empty when the task has none. The copy
        lets a caller consume the result without emptying the parsed task.
    """
    return list(typ.cast("list[dict[str, object]]", task.get(key) or []))


def _assertion_text(task: dict[str, object]) -> str:
    """Return one task's assertion conditions as searchable text.

    Parameters
    ----------
    task : dict[str, object]
        A parsed Ansible task that must use ``ansible.builtin.assert``.

    Returns
    -------
    str
        The task's conditions joined in document order, so a caller can
        require that each outcome it claims is actually checked.
    """
    conditions = task_module(task, "ansible.builtin.assert").get("that")
    assert isinstance(conditions, list), f"{task.get('name')} must assert"
    return " ".join(str(condition) for condition in conditions)


def _module_tasks(
    tasks: list[dict[str, object]], module: str
) -> list[dict[str, object]]:
    """Return the tasks that call one module, at any nesting depth, in order.

    Returns
    -------
    list[dict[str, object]]
        Each task under *tasks*, including those nested in ``block``,
        ``rescue`` or ``always`` sections, that calls *module*.
    """
    return [task for task in iter_yaml_tasks(tasks) if module in task]


def _simulated_tasks(
    tasks: list[dict[str, object]], module: str
) -> list[dict[str, object]]:
    """Return the simulated-evidence tasks that use one module, in order.

    Returns
    -------
    list[dict[str, object]]
        Each task from the simulated-evidence block, at any nesting depth,
        that calls *module*.
    """
    block = find_yaml_task(
        tasks, "Run the verifier against simulated verification evidence"
    )
    return _module_tasks([block], module)


def _simulated_inclusions(tasks: list[dict[str, object]]) -> list[dict[str, object]]:
    """Return every role inclusion the simulated cases run.

    Returns
    -------
    list[dict[str, object]]
        The ``include_role`` tasks written inline in the simulated-evidence
        block, followed by those in the shared case file it includes.
    """
    inline = _simulated_tasks(tasks, "ansible.builtin.include_role")
    shared = _module_tasks(
        load_yaml_tasks(SIMULATED_CASE), "ansible.builtin.include_role"
    )
    return inline + shared


def test_inclusions_nested_in_blocks_and_rescues_are_collected() -> None:
    """A role inclusion hidden in a nested block or rescue is still checked."""
    include = {"ansible.builtin.include_role": {"name": "df12.buildlimits.x"}}
    tasks: list[dict[str, object]] = [
        {
            "block": [
                {"block": [{"name": "deep", **include}]},
                {"name": "plain", "ansible.builtin.debug": {}},
            ],
            "rescue": [{"block": [], "rescue": [{"name": "rescued", **include}]}],
        }
    ]
    found = _module_tasks(tasks, "ansible.builtin.include_role")
    assert [task["name"] for task in found] == ["deep", "rescued"], found


def test_simulated_evidence_runs_only_the_production_verifier() -> None:
    """Every simulated case runs `verify.yml`, never activation or the role."""
    tasks = play_tasks(VERIFY_PLAYBOOK)
    included = _simulated_inclusions(tasks)
    assert len(included) == 4, (
        "three inline cases and the shared case file each need their own "
        f"inclusion: {len(included)}"
    )
    cases = _simulated_tasks(tasks, "ansible.builtin.include_tasks")
    targets = [task.get("ansible.builtin.include_tasks") for task in cases]
    assert targets == [SIMULATED_CASE_INCLUDE] * 3, (
        f"the rotated, mismatched and bare-argv cases share one runner: {targets}"
    )
    for task in included:
        include = task_module(task, "ansible.builtin.include_role")
        assert include.get("name") == "df12.buildlimits.guildmaster", include
        assert include.get("tasks_from") == "verify.yml", (
            "simulated evidence must not activate the service"
        )
        variables = task.get("vars")
        assert isinstance(variables, dict), "each case declares its own policy"
        assert "guildmaster_activate" not in variables, (
            "verification must not be able to start a pool"
        )


def test_simulated_evidence_scopes_its_command_path() -> None:
    """Each inclusion resolves its doubles first, and only for itself."""
    tasks = play_tasks(VERIFY_PLAYBOOK)
    for task in _simulated_inclusions(tasks):
        include = task_module(task, "ansible.builtin.include_role")
        apply = include.get("apply")
        assert isinstance(apply, dict), "the inclusion must declare apply"
        environment = apply.get("environment")
        assert isinstance(environment, dict), "the inclusion needs an environment"
        path = environment.get("PATH")
        assert isinstance(path, str) and path.startswith(
            "{{ guildmaster_simulated_evidence.path }}:"
        ), "only the simulated inclusion may use the owned doubles"


def test_simulated_evidence_cleans_up_and_reports_its_own_outcome() -> None:
    """The block removes its doubles and asserts the classified outcome."""
    tasks = play_tasks(VERIFY_PLAYBOOK)
    block = find_yaml_task(
        tasks, "Run the verifier against simulated verification evidence"
    )
    always = block.get("always")
    assert isinstance(always, list) and always, "the doubles need unconditional cleanup"
    cleanup = find_yaml_task(always, "Remove the simulated-evidence directory")
    assert task_module(cleanup, "ansible.builtin.file").get("state") == "absent", (
        "the owned doubles must be removed after success or refusal"
    )
    assert cleanup.get("when") == "guildmaster_simulated_evidence is defined", (
        "cleanup must not fail before the directory exists"
    )
    required = {
        "Require a disagreeing journal to fail at the agreement assertion": (
            "guildmaster_simulated_mismatch_task",
            "guildmaster_simulated_mismatch",
            "logged capacity 2",
            "names 3",
        ),
        "Require a rotated journal line not to stop verification": (
            "guildmaster_case_outcome.accepted",
        ),
        "Require a configuration mismatch to fail at the capacity assertion": (
            "not guildmaster_case_outcome.accepted",
            "Require the configured capacity",
            "started with capacity 2, not 3",
        ),
        "Require a missing --tokens option to fail closed": (
            "not guildmaster_case_outcome.accepted",
            "Fail when the argument vector establishes no capacity",
            "no --tokens option",
        ),
        "Require a failed query to keep its own message": (
            "guildmaster_simulated_query_task",
            "guildmaster_simulated_query",
            "simulated journal failure",
        ),
        "Require the simulation to have issued only read-only queries": (
            "guildmaster_simulated_commands",
        ),
    }
    for name, fragments in required.items():
        check = find_yaml_task(_sub_tasks(block, "block"), name)
        text = _assertion_text(check)
        for fragment in fragments:
            assert fragment in text, f"{name} must check {fragment!r}: {text}"


def test_simulated_stand_in_daemons_are_stopped_by_identifier() -> None:
    """Only the stand-in processes the block started are stopped, by PID."""
    tasks = play_tasks(VERIFY_PLAYBOOK)
    block = find_yaml_task(
        tasks, "Run the verifier against simulated verification evidence"
    )
    always = _sub_tasks(block, "always")
    stop = find_yaml_task(always, "Stop the stand-in daemon processes")
    argv = task_module(stop, "ansible.builtin.command").get("argv")
    assert argv == ["kill", "{{ item }}"], (
        f"stand-ins must be stopped by recorded identifier, never by pattern: {argv}"
    )
    assert stop.get("loop") == "{{ guildmaster_simulated_pids.values() | list }}", (
        "only the identifiers the block recorded may be stopped"
    )
