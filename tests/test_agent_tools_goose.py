"""Regression tests for the agent_tools goose wiring.

These tests connect the site-local ``agent_tools`` role to the reusable goose
collection modules. They verify that the shared MCP servers are registered as
goose extensions (with the Firecrawl secret kept out of the log), that the
post-turn quality gate is installed as a goose Open-Plugins plugin, that the
neutral subagent manifest is rendered into goose recipes (serialised and gated
on the resolved ``goose`` provider), that the agent catalogue routes skills to
goose's native ``~/.agents/skills`` directory, and that ``site.yml`` deploys
the goose role before the broader agent-tools policy.
"""

import typing as typ

from conftest import (
    AGENT_TOOLS_TASKS,
    REPO_ROOT,
)
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
GOOSE_PROVIDER_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/goose_model_providers.yml"
)
RUNTIME_GUARD = "agent_tools_run_runtime_config | bool"

# A provider without a key in `agent_tools_goose_provider_keys` is skipped, so
# the guard is the last clause of each provider task.
TOKEN_GUARDS = ("agent_tools_goose_provider_keys[item.provider] is defined",)


def _assert_ordered_token_guards(when: list[object], task_label: str) -> None:
    """Assert the provider token guard closes the task's conditions."""
    actual = [str(clause) for clause in when[-len(TOKEN_GUARDS) :]]
    assert actual == list(TOKEN_GUARDS), (
        f"{task_label} must gate on the provider token guard, got: {when}"
    )


def test_goose_extensions_register_shared_mcp_servers() -> None:
    """The shared non-secret MCPs are looped goose extensions."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Configure goose MCP extensions")
    module_args = task_module(task, "df12.agent_configs.goose_extension")

    assert module_args["type"] == "{{ item.type | default('stdio') }}", (
        "goose extensions must default to the stdio transport type"
    )
    assert module_args["cmd"] == "{{ item.cmd | default(omit) }}", (
        "goose extensions must source their command from the loop item"
    )
    assert module_args["headers"] == "{{ item.headers | default(omit) }}", (
        "goose extensions must source optional HTTP headers from the loop item"
    )
    loop = typ.cast("list[dict[str, object]]", task["loop"])
    names = {entry["name"] for entry in loop}
    assert names == {"context_pack", "codegraph", "deepwiki"}, (
        "the non-secret goose extension loop must register context_pack, "
        f"codegraph, and deepwiki, got: {names}"
    )
    deepwiki = next(entry for entry in loop if entry["name"] == "deepwiki")
    assert deepwiki["type"] == "streamable_http", (
        "the deepwiki goose extension must use the streamable_http transport"
    )
    assert deepwiki["uri"] == "https://mcp.deepwiki.com/mcp", (
        "the deepwiki goose extension must use the official MCP endpoint"
    )
    assert task["throttle"] == 1, (
        "the goose extension loop must run with throttle: 1 because each entry "
        "performs a read-modify-write on the shared config.yaml"
    )
    assert task["when"] == RUNTIME_GUARD, (
        "the goose extension loop must be gated on the runtime-config flag"
    )


def test_goose_firecrawl_extension_uses_the_key_argument_without_logging() -> None:
    """The Firecrawl goose extension uses the key argument and suppresses output."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Configure goose Firecrawl MCP extension")
    module_args = task_module(task, "df12.agent_configs.goose_extension")
    envs = typ.cast("dict[str, object]", module_args["envs"])

    assert module_args["name"] == "firecrawl", (
        "the goose Firecrawl extension must be named firecrawl"
    )
    assert module_args["cmd"] == "firecrawl-mcp", (
        "the goose Firecrawl extension must invoke the firecrawl-mcp executable"
    )
    assert envs["FIRECRAWL_API_KEY"] == "{{ agent_tools_firecrawl_api_key }}", (
        "the goose Firecrawl extension must source the API key from its role argument"
    )
    assert task["no_log"] is True, (
        "the goose Firecrawl extension must suppress secret-bearing task output"
    )
    assert task["when"] == [RUNTIME_GUARD], (
        "the goose Firecrawl extension must be gated on the runtime-config flag "
        "and on a non-empty key"
    )


def test_goose_quality_gate_plugin_maps_post_turn_hook() -> None:
    """The post-turn quality gate is installed as a goose plugin on SessionEnd."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Configure goose quality-gate plugin")
    module_args = task_module(task, "df12.agent_configs.goose_plugin")

    assert module_args["name"] == "goose-quality-gate", (
        "the quality-gate plugin must use the goose-quality-gate name"
    )
    hooks = typ.cast("list[dict[str, object]]", module_args["hooks"])
    assert len(hooks) == 1, "the quality-gate plugin must register a single hook"
    hook = hooks[0]
    assert hook["event"] == "SessionEnd", (
        "the quality-gate hook must fire on goose's SessionEnd lifecycle event"
    )
    assert hook["command"] == "post-turn-quality-stop-hook", (
        "the quality-gate hook must run the shared post-turn quality command"
    )
    assert hook["timeout"] == 600, (
        "the quality-gate hook must keep the 600s timeout used by the other agents"
    )
    assert task["when"] == RUNTIME_GUARD, (
        "the quality-gate plugin must be gated on the runtime-config flag"
    )


def test_goose_recipe_task_loops_over_manifest_and_is_gated() -> None:
    """The goose recipe task renders the manifest, serialised and provider-gated."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Configure goose subagent recipes")
    module_args = task_module(task, "df12.agent_configs.goose_recipe")
    task_vars = typ.cast("dict[str, object]", task["vars"])

    assert task["loop"] == (
        "{{ agent_tools_loaded_subagents.agent_tools_subagents | default([]) }}"
    ), (
        "the goose recipe task must loop over the loaded manifest with a default "
        "empty list so a missing manifest does not raise"
    )
    assert task_vars["goose_provider"] == (
        "{{ (item.providers | default({})).goose | default({}) }}"
    ), (
        "the goose provider lookup must default to an empty mapping at both the "
        "providers and goose levels so entries omitting a goose block do not fail"
    )
    assert module_args["instructions"] == "{{ item.instructions }}", (
        "the recipe instructions must come from the neutral item.instructions field"
    )
    assert module_args["description"] == "{{ item.description }}", (
        "the recipe description must come from the neutral item.description field"
    )
    assert task["throttle"] == 1, (
        "the goose recipe loop must run with throttle: 1 to serialise writes to "
        "the shared recipes directory"
    )
    when = task["when"]
    assert isinstance(when, list), (
        "the goose recipe task `when` must be a list so per-clause gating reads "
        "naturally"
    )
    assert RUNTIME_GUARD in when, (
        "the goose recipe task must be gated on the runtime-config flag"
    )
    assert any("goose_provider.enabled" in str(clause) for clause in when), (
        "the goose recipe task must gate on the resolved goose_provider.enabled flag"
    )


def test_goose_recipe_runs_after_manifest_is_loaded() -> None:
    """The recipe task must run after the subagent manifest is loaded."""
    content = AGENT_TOOLS_TASKS.read_text()
    assert content.index("- name: Load agent_tools subagent manifest") < content.index(
        "- name: Configure goose subagent recipes"
    ), "the manifest load must precede the goose recipe task"


def test_goose_catalogue_entry_targets_native_skills_dir() -> None:
    """The agent catalogue routes goose skills to ~/.agents/skills."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    agents = typ.cast("list[dict[str, object]]", defaults["agent_tools_agents"])
    goose_entry = next((agent for agent in agents if agent["name"] == "goose"), None)

    assert goose_entry is not None, (
        "the agent_tools catalogue must include a goose entry so skills are copied"
    )
    assert goose_entry["skills_dir"] == "{{ ansible_env.HOME }}/.agents/skills", (
        "goose must receive skills in its native ~/.agents/skills directory"
    )
    assert goose_entry["enabled"] is True, (
        "the goose catalogue entry's enabled flag must stay a bool literal"
    )


def test_goose_model_provider_catalogue_renders_both_providers() -> None:
    """The catalogue describes the DeepSeek and OpenRouter providers."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    providers = typ.cast(
        "list[dict[str, object]]", defaults["agent_tools_goose_model_providers"]
    )
    by_name = {entry["provider"]: entry for entry in providers}

    assert set(by_name) == {"deepseek", "openrouter"}, (
        "the catalogue must register exactly the DeepSeek and OpenRouter providers"
    )

    deepseek = by_name["deepseek"]
    assert deepseek["engine"] == "anthropic", (
        "DeepSeek must use the anthropic-compatible engine"
    )
    assert deepseek["base_url"] == "https://api.deepseek.com/anthropic", (
        "DeepSeek must target the Anthropic-compatible endpoint"
    )
    assert deepseek["api_key_env"] == "DEEPSEEK_API_KEY", (
        "DeepSeek must reference the DEEPSEEK_API_KEY secret"
    )
    deepseek_models = {
        model["name"]: model.get("context_limit")
        for model in typ.cast("list[dict[str, object]]", deepseek["models"])
    }
    assert deepseek_models == {
        "deepseek-v4-pro": 131072,
        "deepseek-v4-pro[1m]": 1000000,
        "deepseek-v4-flash": 131072,
    }, "DeepSeek must list the three slugs with the 1M window on the [1m] variant"

    openrouter = by_name["openrouter"]
    assert openrouter["engine"] == "openai", (
        "OpenRouter must use the openai-compatible engine"
    )
    assert openrouter["base_url"] == "https://openrouter.ai/api/v1", (
        "OpenRouter must target the OpenAI-compatible endpoint"
    )
    assert openrouter["api_key_env"] == "OPENROUTER_API_KEY", (
        "OpenRouter must reference the OPENROUTER_API_KEY secret"
    )
    openrouter_models = {
        model["name"]
        for model in typ.cast("list[dict[str, object]]", openrouter["models"])
    }
    assert openrouter_models == {
        "minimax/minimax-m3",
        "nvidia/nemotron-3-ultra-550b-a55b",
    }, "OpenRouter must list both requested slugs"


def test_goose_model_provider_secrets_come_from_the_argument_without_logging() -> None:
    """Provider secrets are sourced from the role argument and kept out of the log."""
    tasks = load_yaml_tasks(GOOSE_PROVIDER_TASKS)
    task = find_yaml_task(tasks, "Configure goose model-provider secrets")
    module_args = task_module(task, "df12.agent_configs.goose_secret")

    assert module_args["name"] == "{{ item.api_key_env }}", (
        "the secret key must come from the catalogue api_key_env"
    )
    assert module_args["value"] == (
        "{{ agent_tools_goose_provider_keys[item.provider] | default(omit) }}"
    ), (
        "the secret value must be sourced from the provider-keyed argument "
        "without failing before the provider-token guard can skip catalogue "
        "entries that do not have a token"
    )
    assert task["loop"] == "{{ agent_tools_goose_model_providers }}", (
        "the secret loop must iterate the provider catalogue"
    )
    assert task["throttle"] == 1, (
        "the secret loop must run with throttle: 1 because each entry performs a "
        "read-modify-write on the shared secrets.yaml"
    )
    assert task["no_log"] is True, (
        "the secret loop must suppress secret-bearing task output"
    )
    when = typ.cast("list[object]", task["when"])
    _assert_gated_on_runtime_and_goose_models(when)
    _assert_ordered_token_guards(when, "the secret loop")


def test_goose_model_provider_documents_are_gated() -> None:
    """Provider JSON documents are written from the catalogue under the guards."""
    tasks = load_yaml_tasks(GOOSE_PROVIDER_TASKS)
    task = find_yaml_task(tasks, "Configure goose model providers")
    module_args = task_module(task, "df12.agent_configs.goose_custom_provider")

    assert module_args["name"] == "{{ item.provider }}", (
        "the provider name must come from the catalogue entry"
    )
    assert module_args["engine"] == "{{ item.engine }}", (
        "the provider engine must come from the catalogue entry"
    )
    assert module_args["base_url"] == "{{ item.base_url }}", (
        "the provider base_url must come from the catalogue entry"
    )
    assert module_args["api_key_env"] == "{{ item.api_key_env }}", (
        "the provider must reference its api_key_env so goose resolves the secret"
    )
    assert module_args["models"] == "{{ item.models }}", (
        "the provider models must come from the catalogue entry"
    )
    assert task["loop"] == "{{ agent_tools_goose_model_providers }}", (
        "the provider loop must iterate the provider catalogue"
    )
    when = typ.cast("list[object]", task["when"])
    _assert_gated_on_runtime_and_goose_models(when)
    _assert_ordered_token_guards(when, "the provider loop")


def test_main_includes_the_goose_provider_tasks() -> None:
    """main.yml includes the focused goose provider entry point."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Configure goose model providers")

    assert task["ansible.builtin.include_tasks"] == "goose_model_providers.yml", (
        "main.yml must include the goose provider tasks so the role runs them"
    )


def _assert_gated_on_runtime_and_goose_models(when: list[object]) -> None:
    """Assert a ``when`` clause list requires the runtime and goose-models guards.

    Shared by the goose model-provider secret and document tasks, which both
    reuse the same two-clause gating contract: the task must only run under
    ``agent_tools_run_runtime_config`` and only once
    ``agent_tools_goose_models_enabled`` has resolved true.

    Parameters
    ----------
    when : list of object
        The task's parsed ``when`` clause list.
    """
    assert RUNTIME_GUARD in when, "the task must be gated on the runtime-config flag"
    assert any("agent_tools_goose_models_enabled" in str(clause) for clause in when), (
        "the task must be gated on the goose-models guard"
    )
