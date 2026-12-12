"""Regression tests for Codex, Claude, and Factory Droid subagent wiring.

The manifest content contracts (models, tool grants, scrutineer prose)
moved to the public agent-helper-scripts repository alongside the
canonical manifest at agents/subagents.yml. All three providers consume
that shared manifest while preserving their provider-specific arguments
and runtime gates.
"""

import dataclasses
import typing as typ
from pathlib import Path

import pytest
from conftest import AGENT_TOOLS_SUBAGENT_MANIFEST_TASKS, AGENT_TOOLS_TASKS
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module


def _load_yaml_mapping(path: Path) -> dict[str, object]:
    """Load a YAML file expected to contain a top-level mapping.

    Shared generic helper (also imported by ``test_agent_tools_runtime``);
    distinct from :func:`subagent_manifest.load_subagent_entry`, which is
    specific to the subagent manifest.

    Returns
    -------
    dict[str, object]
    Returned value.
    """
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{path} must contain a YAML mapping"
    return typ.cast("dict[str, object]", data)


@dataclasses.dataclass(frozen=True, slots=True)
class _ProviderTaskSpec:
    """Describe the manifest wiring expected for a subagent provider."""

    task_name: str
    module_key: str
    provider_var: str
    provider_slug: str
    extra_module_assertions: dict[str, tuple[str, str]]
    instructions_arg: str


def _assert_provider_task_wires_manifest(spec: _ProviderTaskSpec) -> None:
    """Assert that a provider subagent task correctly wires all manifest fields."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, spec.task_name)
    module_args = task_module(task, spec.module_key)
    task_vars = typ.cast("dict[str, object]", task["vars"])

    assert task["loop"] == (
        "{{ agent_tools_loaded_subagents.agent_tools_subagents | default([]) }}"
    ), (
        f"{spec.task_name} must loop over the loaded manifest with a default empty "
        "list so a missing manifest does not raise"
    )
    assert task_vars[spec.provider_var] == (
        f"{{{{ (item.providers | default({{}})).{spec.provider_slug} | default({{}}) }}}}"
    ), (
        f"{spec.provider_slug} provider lookup must default to an empty mapping at "
        f"both the providers and {spec.provider_slug} levels so entries omitting a "
        f"{spec.provider_slug} block do not fail with an undefined-variable error"
    )
    assert module_args["model"] == (
        f"{{{{ {spec.provider_var}.model | default(omit) }}}}"
    ), f"model must come from the resolved {spec.provider_var} mapping"
    for arg, (expected, msg) in spec.extra_module_assertions.items():
        assert module_args[arg] == expected, msg
    assert module_args[spec.instructions_arg] == "{{ item.instructions }}", (
        f"{spec.instructions_arg} must come from the neutral item.instructions field"
    )
    when = task["when"]
    assert isinstance(when, list), (
        f"{spec.task_name} `when` must be a list so per-clause gating reads naturally"
    )
    assert any(f"{spec.provider_var}.enabled" in str(clause) for clause in when), (
        f"{spec.task_name} must gate on the resolved {spec.provider_var}.enabled flag"
    )


@pytest.mark.parametrize(
    "spec",
    [
        pytest.param(
            _ProviderTaskSpec(
                task_name="Configure Codex CLI subagents",
                module_key="df12.agent_configs.codex_cli_subagent",
                provider_var="codex_provider",
                provider_slug="codex",
                extra_module_assertions={
                    "model_reasoning_effort": (
                        "{{ codex_provider.reasoning_effort | default(omit) }}",
                        "Codex reasoning effort must come from the resolved codex_provider mapping",
                    ),
                    "sandbox_mode": (
                        "{{ codex_provider.sandbox_mode | default(omit) }}",
                        "Codex sandbox_mode must come from the resolved codex_provider mapping",
                    ),
                },
                instructions_arg="developer_instructions",
            ),
            id="codex",
        ),
        pytest.param(
            _ProviderTaskSpec(
                task_name="Configure Claude Code subagents",
                module_key="df12.agent_configs.claude_code_subagent",
                provider_var="claude_provider",
                provider_slug="claude",
                extra_module_assertions={
                    "tools": (
                        "{{ claude_provider.tools | default(omit) }}",
                        "Claude tools must come from the resolved claude_provider mapping",
                    ),
                    "extra_frontmatter": (
                        "{{ claude_provider.extra_frontmatter | default({}) }}",
                        "Claude extra_frontmatter must come from the resolved claude_provider mapping",
                    ),
                },
                instructions_arg="prompt",
            ),
            id="claude",
        ),
    ],
)
def test_subagent_task_loops_over_external_manifest(spec: _ProviderTaskSpec) -> None:
    """Each provider task must pass its manifest fields through unchanged."""
    _assert_provider_task_wires_manifest(spec)


def test_factory_droid_task_loops_over_external_manifest() -> None:
    """Factory Droid must receive the shared subagents named in AGENTS.md."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Configure Factory Droid subagents")
    module_args = task_module(task, "df12.agent_configs.factory_droid_droid")

    assert task["loop"] == "{{ agent_tools_loaded_subagents.agent_tools_subagents }}", (
        "Factory Droid must require the manifest loaded by its runtime gate"
    )
    assert all(
        condition
        for condition in (
            module_args["name"] == "{{ item.name }}",
            module_args["slug"] == "{{ item.slug | default(omit) }}",
            module_args["state"] == "{{ item.state | default('present') }}",
            module_args["scope"] == "user",
            module_args["description"] == "{{ item.description }}",
            module_args["body"] == "{{ item.instructions }}",
            task["register"] == "agent_tools_factory_droid_subagent_results",
        )
    ), "Factory Droid task must pass manifest fields through to the module"
    assert task["when"] == [
        "agent_tools_factory_droid_requested | bool",
        "agent_tools_configure_factory_droid_runtime | bool",
        "agent_tools_run_runtime_config | bool",
    ], "Factory Droid subagents must follow the Droid runtime gates"


def test_factory_droid_subagent_report_is_bounded_and_token_safe() -> None:
    """Factory Droid outcomes expose paths without repeating prompt bodies."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Report Factory Droid subagent provisioning outcomes")
    debug_args = task_module(task, "ansible.builtin.debug")
    message = str(debug_args["msg"])

    assert all(
        fragment in message
        for fragment in ("result.item.name", "result.changed", "result.path")
    ), "Factory Droid status must name each result, its change state, and its path"
    assert "instructions" not in message, (
        "Factory Droid status must not repeat subagent instructions"
    )
    assert debug_args["verbosity"] == 1, (
        "Factory Droid status must be emitted only at verbosity level one"
    )
    assert task["loop"] == (
        "{{ agent_tools_factory_droid_subagent_results.results | default([]) }}"
    ), "Factory Droid status must iterate over the registered provisioning results"
    assert task["when"] == [
        "agent_tools_run_runtime_config | bool",
        "not (result.skipped | default(false))",
    ], "Factory Droid status must follow the runtime and non-skipped result gates"


class TestSubagentManifestLoad:
    """Static wiring assertions for the subagent manifest-load tasks."""

    def test_subagent_manifest_loaded_via_included_tasks(self) -> None:
        """The role must include the manifest-load tasks before provider tasks."""
        tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
        load_task = find_yaml_task(tasks, "Load agent_tools subagent manifest")

        assert load_task["ansible.builtin.include_tasks"] == "subagent_manifest.yml", (
            "the manifest load must be delegated to the dedicated task file so "
            "the remote read and its guard stay independently testable"
        )
        assert "agent_tools_run_runtime_config" in str(load_task["when"]), (
            "the manifest load must stay gated on agent_tools_run_runtime_config "
            "so Molecule converge runs skip it"
        )

        content = AGENT_TOOLS_TASKS.read_text()
        assert (
            content.index("- name: Load agent_tools subagent manifest")
            < content.index("- name: Configure Codex CLI subagents")
            < content.index("- name: Configure Claude Code subagents")
            < content.index("- name: Configure Factory Droid subagents")
        ), "manifest load must precede every provider subagent task"

    def test_subagent_manifest_tasks_read_the_manifest_remotely(self) -> None:
        """The manifest-load tasks must read the checkout on the managed host."""
        tasks = load_yaml_tasks(AGENT_TOOLS_SUBAGENT_MANIFEST_TASKS)
        manifest_path = "{{ agent_tools_repos.agent_helper }}/agents/subagents.yml"

        stat_task = find_yaml_task(
            tasks, "Check agent-helper-scripts subagent manifest"
        )
        stat_args = task_module(stat_task, "ansible.builtin.stat")
        assert stat_args["path"] == manifest_path, (
            "the guard must stat the manifest file itself, not just the checkout"
        )

        guard_task = find_yaml_task(
            tasks, "Assert the subagent manifest is present in the helper checkout"
        )
        guard_args = task_module(guard_task, "ansible.builtin.assert")
        assert guard_args["that"] == [
            "agent_tools_subagent_manifest_stat.stat.exists | default(false)"
        ], "the guard must assert on the registered stat result"
        fail_msg = typ.cast("str", guard_args["fail_msg"])
        assert "agents/subagents.yml is missing" in " ".join(fail_msg.split()), (
            "a missing checkout must fail with a message naming the absent path"
        )
        assert "agent_tools_clone_remote_repos" in fail_msg, (
            "the failure message must point the operator at the clone toggle"
        )

        slurp_task = find_yaml_task(
            tasks, "Read agent_tools subagent manifest from the helper checkout"
        )
        slurp_args = task_module(slurp_task, "ansible.builtin.slurp")
        assert slurp_args["src"] == manifest_path, (
            "the manifest must be slurped from the managed host's checkout so "
            "remote provisioning reads the remote file, not a controller path"
        )

        parse_task = find_yaml_task(tasks, "Parse agent_tools subagent manifest")
        set_fact = task_module(parse_task, "ansible.builtin.set_fact")
        parsed = " ".join(str(set_fact["agent_tools_loaded_subagents"]).split())
        assert parsed == (
            "{{ agent_tools_subagent_manifest_raw.content | b64decode | from_yaml }}"
        ), (
            "the slurped manifest must be base64-decoded and parsed as YAML into "
            "agent_tools_loaded_subagents so downstream loops keep their shape"
        )


# The Codex multi-agent visibility flag now lives at
# tests/test_agent_tools_codex.py::test_codex_multi_agent_role_selector_is_visible,
# introduced upstream in commit 73d0bb3. That test asserts the same
# path/key/value/mode contract on the renamed `Expose Codex multi-agent
# role selector` task, so the duplicate here would only drift apart.
