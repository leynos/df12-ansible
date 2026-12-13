"""Keep the container's real systemd parser cases inside one observation run.

The CodeGraph daemon scenario is the only place a real
``systemd-analyze --system verify`` may run, and it must stay on the disposable
platform. These checks read the scenario's playbooks and its container-only
observation module: what they assert is the relationships the scenario relies
on -- one module invocation, a structured case vector, expected verdicts that
stay in the play, and no host delegation -- not the shape of any one task.

The reading and evaluation layer lives in
:mod:`codegraph_parser_scenario_support`, so this module states the contract
and nothing else.
"""

from __future__ import annotations

import copy
import typing as typ

from codegraph_daemon_expression_utils import (
    daemon_tasks,
    evaluate,
    evaluate_value,
    expression_text,
)
from codegraph_parser_scenario_support import (
    MEMORY_VARIABLES,
    MODULE,
    _directive_names,
    _host_bound_tasks,
    _parser_inputs,
    _parser_play,
    _parser_task,
    _scenario_config,
    _scenario_play,
    _single_value,
    _verdict,
)
from conftest import REPO_ROOT
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping


def test_real_parser_checks_are_confined_to_container_verification() -> None:
    """Keep all real parser cases at the end of the isolated Molecule play."""
    verify = _scenario_play("verify.yml")
    _assert_parser_runs_last(verify[0])
    assert _parser_play().get("connection") != "local", (
        "The parser play must not force a local connection"
    )
    _assert_no_host_delegation()
    config = _scenario_config()
    _assert_platform_isolation(config)
    _assert_module_paths(config)
    _assert_one_module_invocation_covers_the_vector()
    cases, expected = _parser_inputs()
    _assert_case_corpus(cases, expected)
    _assert_cases_agree(cases, expected)


def _assert_parser_runs_last(play: dict[str, object]) -> None:
    """Require the parser import after every live-engine check."""
    assert play["hosts"] == "all", "Verification must target the disposable platform"
    assert play.get("connection") != "local", (
        "Verification must use the platform connection, not the controller's"
    )
    tasks = typ.cast("list[dict[str, object]]", play["tasks"])
    assert tasks[-1]["ansible.builtin.import_tasks"] == "quota_parser.yml", (
        "The destructive parser must run after live-unit checks"
    )
    assert tasks[-6]["ansible.builtin.import_tasks"] == "verify_failure_sequence.yml", (
        "Recovery and process ownership must be verified before the parser probe"
    )
    assert tasks[-5]["ansible.builtin.import_tasks"] == "liveness.yml", (
        "The liveness restart follows the failure sequence and precedes hand-off"
    )
    assert tasks[-4]["ansible.builtin.import_tasks"] == "telemetry.yml", (
        "The telemetry check reads the liveness restart and precedes hand-off"
    )
    assert tasks[-3]["ansible.builtin.import_tasks"] == "oom_recovery.yml", (
        "The OOM restart follows every live-engine check and precedes hand-off"
    )
    assert tasks[-2]["ansible.builtin.import_tasks"] == "journal_handoff.yml", (
        "Hand-off follows live-engine verification and precedes the final parser probe"
    )


def _assert_platform_isolation(config: dict[str, object]) -> None:
    """Require an isolated container that owns its runtime filesystem."""
    platform = typ.cast("list[dict[str, object]]", config["platforms"])[0]
    assert typ.cast("str", platform["name"]).endswith("${MOLECULE_INSTANCE_SUFFIX}"), (
        "Container names must be isolated between test runs"
    )
    assert "--tmpfs=/run:rw" in typ.cast("list[str]", platform["extra_opts"]), (
        "The container must own its runtime filesystem"
    )
    volumes = typ.cast("list[str]", platform["volumes"])
    assert not any("/run/user" in volume for volume in volumes), (
        "Host user runtime directories must never be mounted"
    )


def _assert_module_paths(config: dict[str, object]) -> None:
    """Require the scenario module without discarding the collection paths."""
    environment = typ.cast(
        "dict[str, str]", typ.cast("dict[str, object]", config["provisioner"])["env"]
    )
    library = environment["ANSIBLE_LIBRARY"]
    assert library.startswith("${MOLECULE_SCENARIO_DIRECTORY}/library:"), (
        "The scenario-owned module must resolve from its own directory"
    )
    for module_dir in (
        "df12/packaging/plugins/modules",
        "df12/agent_configs/plugins/modules",
    ):
        assert module_dir in library, (
            f"Adding the scenario module path must keep {module_dir}"
        )
    assert "ANSIBLE_COLLECTIONS_PATH" in environment, (
        "Adding the scenario module path must keep the collection paths"
    )
    lint = typ.cast("str", config["lint"])
    for lint_path in (
        "molecule/rocky10-codegraph-daemon/library",
        "df12/packaging/plugins/modules",
        "df12/agent_configs/plugins/modules",
    ):
        assert lint_path in lint, f"The lint export must include {lint_path}"


def _assert_case_corpus(
    cases: list[dict[str, object]], expected: list[dict[str, object]]
) -> None:
    """Require the boundary cases and their independent verdicts."""
    assert [case["id"] for case in cases] == [entry["id"] for entry in expected], (
        "The play's verdicts must line up with the requested cases"
    )
    assert len({case["id"] for case in cases}) == len(cases), (
        "Case identities must be unique"
    )
    assert all(set(case) == {"id", "directives"} for case in cases), (
        "The module rejects unknown case keys, so verdicts stay in the play"
    )
    families = [_directive_names(case)[0] for case in cases]
    assert families.count("CPUQuota") == 5, (
        "Keep the invalid control and four quota boundaries"
    )
    assert families.count("MemoryHigh") == 9, (
        "Keep honoured and rejected memory size forms"
    )
    assert families.count("MemorySwapMax") == 7, (
        "Keep the swap grammar, including the literal zero systemd alone honours"
    )
    assert {typ.cast("bool", entry["honoured"]) for entry in expected} == {
        True,
        False,
    }, "The cases must include both honoured and rejected values"


def test_the_play_fails_a_rejected_case_it_calls_honoured() -> None:
    """Prove the verdict task rejects a directive the parser dropped.

    A zero exit is not acceptance: the rejected observation here exits zero and
    reports only on stderr. A comparison that was removed, inverted or reduced
    to a constant would accept it, so the case would stop testing the parser.
    """
    task = _parser_task("Assert each case returns the expected verdict")
    rejected = {
        "id": "invalid-control",
        "returncode": 0,
        "stderr": (
            "quota-invalid-control.service:3: Invalid CPU quota 'banana%', ignoring.\n"
        ),
    }
    honoured = {**rejected, "stderr": ""}
    expected_honoured = {"id": "invalid-control", "honoured": True}
    expected_rejected = {"id": "invalid-control", "honoured": False}

    assert _verdict(task, rejected, expected_honoured) is False, (
        "a dropped directive with a zero exit must fail a case marked honoured"
    )
    assert _verdict(task, honoured, expected_honoured) is True, (
        "an accepted directive must pass a case marked honoured"
    )
    assert _verdict(task, rejected, expected_rejected) is True, (
        "a dropped directive must pass a case marked rejected"
    )
    assert _verdict(task, honoured, expected_rejected) is False, (
        "the comparison must not be inverted or reduced to a constant"
    )


def test_the_host_bound_sweep_sees_the_owning_block_and_its_tasks() -> None:
    """Prove the sweep catches every host-bound form at any depth.

    The parser play is a single block task, so a sweep that only walked the
    block's children would miss a ``delegate_to`` on the block itself, and a
    ``local_action`` moves the parser onto the controller just as surely.
    """
    play = copy.deepcopy(_parser_play())
    play["delegate_to"] = "localhost"
    block = typ.cast("list[dict[str, object]]", play["block"])
    block[0]["local_action"] = "ansible.builtin.command"
    block[1]["delegate_to"] = "localhost"
    block[2]["connection"] = "local"

    assert _host_bound_tasks([play]) == [
        "tasks[0]",
        "tasks[0].block[0]",
        "tasks[0].block[1]",
        "tasks[0].block[2]",
    ], "The sweep must report the owning block and each nested host-bound task"


def _assert_no_host_delegation() -> None:
    """Require every task that can own the parser to run on the container.

    The check takes the owning task of the parser play, not just its children,
    because ``_walk_tasks`` yields the task it is given before recursing. That
    covers a ``delegate_to`` on the block itself as well as on any task inside
    it: either would move the real parser onto the host while the immediate
    tasks of ``verify.yml`` still looked clean.
    """
    plays = (
        ("verify.yml", _scenario_play("verify.yml")[0]["tasks"]),
        ("quota_parser.yml", [_parser_play()]),
    )
    for name, tasks in plays:
        host_bound = _host_bound_tasks(typ.cast("list[dict[str, object]]", tasks))
        assert not host_bound, (
            f"{name} must not run the parser away from the platform: {host_bound}"
        )


def _assert_one_module_invocation_covers_the_vector() -> None:
    """Require one module call, no per-case remote work and no play cleanup."""
    play = _parser_play()
    block = typ.cast("list[dict[str, object]]", play["block"])
    runs = [task for task in block if "codegraph_quota_parser_info" in task]
    assert len(runs) == 1, "One module invocation must cover the whole case vector"
    arguments = typ.cast("dict[str, object]", runs[0]["codegraph_quota_parser_info"])
    assert arguments["required_parser_version"] == "257", (
        "The observation must pin the parser the scenario was written for"
    )
    assert arguments["cases"] == "{{ agent_tools_quota_parser_cases }}", (
        "The module must receive the validated vector unchanged"
    )
    assert not [task for task in block if "ansible.builtin.command" in task], (
        "No per-case remote command may remain"
    )
    assert not [task for task in block if "ansible.builtin.copy" in task], (
        "The module writes the probe units, so no copy loop may remain"
    )
    assert not play.get("always"), (
        "The module reclaims its own probe state; a play cleanup would mask a failure"
    )
    assert any("ansible.builtin.stat" in task for task in block), (
        "The play must observe that the probe directory was reclaimed"
    )
    source = MODULE.read_text(encoding="utf-8")
    assert '"--system", "verify"' in source, (
        "The probe must use the system scope inside the disposable platform"
    )
    assert '"--user"' not in source, "The probe must never address a user manager"


def _assert_cases_agree(
    cases: list[dict[str, object]], expected: list[dict[str, object]]
) -> None:
    """Require every container case to match the role's own validation gate."""
    constants = load_yaml_mapping(
        REPO_ROOT
        / "ansible/ansible_collections/df12/workstation/roles/agent_tools/vars/main.yml"
    )
    forms = constants["agent_tools_codegraph_engine_memory_size_forms"]
    swap_forms = typ.cast(
        "list[str]",
        evaluate_value(
            expression_text(
                constants["agent_tools_codegraph_engine_memory_swap_forms"]
            ),
            agent_tools_codegraph_engine_memory_size_forms=forms,
        ),
    )
    cpu = typ.cast(
        "dict[str, object]",
        find_yaml_task(daemon_tasks(), "Verify CodeGraph engine CPU limits")[
            "ansible.builtin.assert"
        ],
    )
    cpu_expression = typ.cast("list[str]", cpu["that"])[1]
    memory = typ.cast(
        "dict[str, object]",
        find_yaml_task(daemon_tasks(), "Verify CodeGraph engine memory limits")[
            "ansible.builtin.assert"
        ],
    )
    memory_expressions = typ.cast("list[str]", memory["that"])
    grammar = _MemoryGrammar(
        expressions=dict(
            zip(MEMORY_VARIABLES.values(), memory_expressions, strict=True)
        ),
        variables={
            "agent_tools_codegraph_daemon_memory_high": "8G",
            "agent_tools_codegraph_daemon_memory_max": "8G",
            "agent_tools_codegraph_daemon_memory_swap_max": "0",
            "agent_tools_codegraph_engine_memory_size_forms": forms,
            "agent_tools_codegraph_engine_memory_swap_forms": swap_forms,
        },
    )
    for case, entry in zip(cases, expected, strict=True):
        value = _single_value(case)
        honoured = typ.cast("bool", entry["honoured"])
        directives = _directive_names(case)
        if directives == ["CPUQuota"]:
            # The quota case shares one value with the memory cases, so it is
            # compared with the quota gate alone.
            assert (
                evaluate(cpu_expression, agent_tools_codegraph_daemon_cpu_quota=value)
                is honoured
            ), f"{value!r} must agree with the role's quota gate"
            continue
        # A paired case pins one value against every gate it names, so a wrong
        # MemoryMax gate cannot hide behind a correct MemoryHigh gate.
        for directive in directives:
            _assert_memory_case_agrees(
                grammar, MEMORY_VARIABLES[directive], value, honoured
            )


class _MemoryGrammar(typ.NamedTuple):
    """The role expressions and shared variables one memory case evaluates."""

    expressions: dict[str, str]
    variables: dict[str, object]


def _assert_memory_case_agrees(
    grammar: _MemoryGrammar, variable: str, value: str, honoured: bool
) -> None:
    """Compare one memory case with the role expression that guards it."""
    values = {**grammar.variables, variable: value}
    assert evaluate(grammar.expressions[variable], **values) is honoured, (
        f"{variable}={value!r} must agree with the real parser"
    )
