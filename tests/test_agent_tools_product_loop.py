"""Property tests for repository-module selection and owner coordination.

The role stores the effective repository list, native destination and
eligibility for each agent, then invokes one collection module per agent. The
properties below render the role's actual Jinja expressions with Ansible's
filter implementations and compare their results with a small policy model.
"""

import functools
import posixpath
import typing as typ
from operator import itemgetter
from pathlib import Path

import jinja2
import pytest
from ansible.plugins.filter.core import FilterModule
from hypothesis import given, settings
from hypothesis import strategies as st
from jinja2.nativetypes import NativeEnvironment
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
RESOLVE_TASK = "Resolve agent skill repository policy"
AGENT_NAMES = ("codex", "claude", "cursor", "factory_droid", "goose")
TASKS_BY_AGENT = {
    "codex": (
        "Install repository skills for Codex CLI",
        "df12.agent_configs.codex_cli_skill_repos",
    ),
    "claude": (
        "Install repository skills for Claude Code",
        "df12.agent_configs.claude_code_skill_repos",
    ),
    "cursor": (
        "Install repository skills for Cursor CLI",
        "df12.agent_configs.cursor_cli_skill_repos",
    ),
    "factory_droid": (
        "Install repository skills for Factory Droid",
        "df12.agent_configs.factory_droid_skill_repos",
    ),
    "goose": (
        "Install repository skills for goose",
        "df12.agent_configs.goose_skill_repos",
    ),
}
MODULE_TASKS = dict(TASKS_BY_AGENT.values())

_ENVIRONMENT = NativeEnvironment(undefined=jinja2.StrictUndefined)
_ENVIRONMENT.filters.update(FilterModule().filters())


@functools.cache
def _role_tasks() -> list[dict[str, object]]:
    """Load the immutable role task source once for this test module."""
    return load_yaml_tasks(AGENT_TOOLS_TASKS)


@functools.cache
def _template(expression: str) -> jinja2.Template:
    """Compile one role expression using the Ansible filter implementations."""
    return _ENVIRONMENT.from_string(expression)


def _render(expression: str, **variables: object) -> object:
    """Render a role expression while preserving native lists and mappings."""
    return typ.cast("object", _template(expression).render(**variables))


def _resolver_expression() -> str:
    """Return the set_fact expression that resolves each catalogue entry."""
    task = find_yaml_task(_role_tasks(), RESOLVE_TASK)
    fact = typ.cast("dict[str, object]", task["ansible.builtin.set_fact"])
    return typ.cast("str", fact["agent_tools_skill_agents"])


def _resolve_agents(
    agents: "cabc.Sequence[cabc.Mapping[str, object]]",
    default_repositories: "cabc.Sequence[cabc.Mapping[str, object]]",
) -> list[dict[str, object]]:
    """Apply the role's own per-agent set_fact expression to a catalogue."""
    resolved: list[dict[str, object]] = []
    for agent in agents:
        result = _render(
            _resolver_expression(),
            agent=agent,
            agent_tools_skill_agents=resolved,
            agent_tools_skill_repositories=default_repositories,
        )
        assert isinstance(result, list), "the role resolver must append to a list"
        resolved = typ.cast("list[dict[str, object]]", result)
    return resolved


def _selected_agent(
    task_name: str,
    agents: list[dict[str, object]],
) -> dict[str, object]:
    """Render one module task's selector against the resolved catalogue."""
    task = find_yaml_task(_role_tasks(), task_name)
    task_vars = typ.cast("dict[str, object]", task["vars"])
    result = _render(
        typ.cast("str", task_vars["skill_agent"]),
        agent_tools_skill_agents=agents,
    )
    assert isinstance(result, dict), "a missing role entry must select an empty mapping"
    return typ.cast("dict[str, object]", result)


def _task_runs(task: dict[str, object], selected: dict[str, object]) -> bool:
    """Evaluate the task's actual when clauses with Ansible's bool filter."""
    when = task.get("when", [])
    clauses = [when] if isinstance(when, str) else typ.cast("list[str]", when)
    return all(
        bool(_render("{{ " + clause + " }}", skill_agent=selected))
        for clause in clauses
    )


def _coordinated_owners(
    agents: list[dict[str, object]], target: dict[str, object]
) -> list[str]:
    """Render the repository module's co-owner expression for one agent."""
    task_name, module = TASKS_BY_AGENT[typ.cast("str", target["name"])]
    task = find_yaml_task(_role_tasks(), task_name)
    arguments = typ.cast("dict[str, object]", task[module])
    owners = _render(
        typ.cast("str", arguments["coordinated_owners"]),
        agent_tools_skill_agents=agents,
        skill_agent=target,
    )
    assert isinstance(owners, list), "coordinated owners must render as a list"
    return typ.cast("list[str]", owners)


@pytest.fixture(scope="module", autouse=True)
def _warm_role_resolver() -> None:
    """Keep one-time role parsing and template setup outside property timing."""
    _template(_resolver_expression()).render(
        agent={"name": "codex", "skills_dir": "skills"},
        agent_tools_skill_agents=[],
        agent_tools_skill_repositories=[],
    )


_REPOSITORY = st.fixed_dictionaries({"url": st.text(min_size=1, max_size=40)})
_REPOSITORIES = st.lists(
    _REPOSITORY,
    max_size=6,
    unique_by=itemgetter("url"),
)
_AGENT = st.fixed_dictionaries(
    {
        "name": st.sampled_from(AGENT_NAMES),
        "skills_dir": st.text(min_size=1, max_size=60),
    },
    optional={
        "enabled": st.booleans(),
        "copy_allowed": st.booleans(),
        "skill_repositories": _REPOSITORIES,
    },
)
_AGENTS = st.lists(_AGENT, max_size=len(AGENT_NAMES), unique_by=itemgetter("name"))


@given(agents=_AGENTS, defaults=_REPOSITORIES)
@settings(max_examples=100)
def test_role_resolver_applies_overrides_paths_and_eligibility(
    agents: list[dict[str, object]], defaults: list[dict[str, object]]
) -> None:
    """Use the role expression to resolve override, path and eligibility policy."""
    resolved = _resolve_agents(agents, defaults)
    assert len(resolved) == len(agents), (
        "Policy resolution must preserve every catalogue agent"
    )

    for source, effective in zip(agents, resolved, strict=True):
        enabled = typ.cast("bool", source.get("enabled", True))
        copy_allowed = typ.cast("bool", source.get("copy_allowed", True))
        expected_repositories = source.get("skill_repositories", defaults)
        assert effective["name"] == source["name"], (
            "Resolved policy must retain the agent name"
        )
        assert effective["skills_dir"] == posixpath.normpath(
            typ.cast("str", source["skills_dir"])
        ), "Resolved skill paths must be normalized for shared-root comparisons"
        assert effective["skill_repositories"] == expected_repositories, (
            "Resolved sources must apply the agent override or shared defaults"
        )
        assert effective["enabled"] is enabled, (
            "Resolved enablement must match the catalogue flag"
        )
        assert effective["copy_allowed"] is copy_allowed, (
            "Resolved copy permission must match the catalogue flag"
        )
        assert effective["eligible"] is (enabled and copy_allowed), (
            "Eligibility requires both enablement and copy permission"
        )


@given(agents=_AGENTS, defaults=_REPOSITORIES)
@settings(max_examples=100)
def test_shared_destination_owners_require_matching_eligible_policy(
    agents: list[dict[str, object]], defaults: list[dict[str, object]]
) -> None:
    """Coordinate only eligible peers with the same path and source list."""
    resolved = _resolve_agents(agents, defaults)

    for target in resolved:
        expected = [
            typ.cast("str", peer["name"])
            for peer in resolved
            if peer["eligible"]
            and peer["skills_dir"] == target["skills_dir"]
            and peer["skill_repositories"] == target["skill_repositories"]
            and peer["name"] != target["name"]
        ]
        assert _coordinated_owners(resolved, target) == expected, (
            f"unexpected owners for {target['name']!r}: expected {expected!r}"
        )


def test_codex_and_goose_share_matching_pinned_repository_owners() -> None:
    """Include both shared-root agents only when their repository pins match."""
    browser = {
        "url": "https://github.com/vercel-labs/agent-browser.git",
        "version": "v0.34.0",
        "include": ["agent-browser"],
        "refresh": "missing",
    }
    shared_root = "/home/operator/.agents/skills"
    agents = [
        {"name": "codex", "skills_dir": shared_root},
        {"name": "goose", "skills_dir": "/home/operator/.agents/work/../skills"},
    ]
    resolved = _resolve_agents(agents, [browser])
    codex, goose = resolved

    assert codex["skill_repositories"] == [browser], (
        "Codex must retain its pinned browser repository override"
    )
    assert goose["skill_repositories"] == [browser], (
        "goose must retain its pinned browser repository override"
    )
    assert _coordinated_owners(resolved, codex) == ["goose"], (
        "Codex must coordinate matching goose ownership"
    )
    assert _coordinated_owners(resolved, goose) == ["codex"], (
        "goose must coordinate matching Codex ownership"
    )

    excluded_peers = [
        ({"enabled": False}, "disabled"),
        ({"copy_allowed": False}, "copy-disallowed"),
        ({"skills_dir": shared_root + "-other"}, "different-path"),
        (
            {"skill_repositories": [{**browser, "version": "v0.34.1"}]},
            "different-repositories",
        ),
    ]
    for peer_override, reason in excluded_peers:
        peer = {"name": "goose", "skills_dir": shared_root, **peer_override}
        resolved = _resolve_agents(
            [{"name": "codex", "skills_dir": shared_root}, peer], [browser]
        )
        for target in resolved:
            if target["eligible"]:
                assert _coordinated_owners(resolved, target) == [], (
                    f"{target['name']} must not share ownership with a "
                    f"nonmatching peer: {reason}"
                )


@given(agents=_AGENTS, repository_count=st.integers(min_value=0, max_value=12))
@settings(max_examples=60)
def test_module_launch_count_does_not_scale_with_repository_list_size(
    agents: list[dict[str, object]], repository_count: int
) -> None:
    """One native task runs per eligible agent for any source-list length."""
    repositories = [
        {"url": f"https://example.invalid/repo-{index}"}
        for index in range(repository_count)
    ]
    resolved = _resolve_agents(agents, repositories)
    default_repository_lists = [
        effective["skill_repositories"]
        for source, effective in zip(agents, resolved, strict=True)
        if "skill_repositories" not in source
    ]
    assert all(
        effective_repositories == repositories
        for effective_repositories in default_repository_lists
    ), "Source selection must preserve every default repository"
    tasks = _role_tasks()
    calls = 1  # DeepSeek's separate, unconditional agent-browser-only module task.

    for task_name, module_name in MODULE_TASKS.items():
        task = find_yaml_task(tasks, task_name)
        selected = _selected_agent(task_name, resolved)
        if _task_runs(task, selected):
            arguments = typ.cast("dict[str, object]", task[module_name])
            passed_repositories = _render(
                typ.cast("str", arguments["repositories"]), skill_agent=selected
            )
            assert passed_repositories == selected["skill_repositories"], (
                "Each adapter must receive its selected agent repository list"
            )
            calls += 1

    expected = sum(bool(agent["eligible"]) for agent in resolved) + 1
    assert calls == expected, (
        "module invocations must depend on eligible agents, not repository count"
    )
