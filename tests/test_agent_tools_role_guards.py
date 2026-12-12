"""Contracts for per-agent repository skill module wiring in agent_tools."""

import typing as typ
from pathlib import Path

from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
AGENT_TOOLS_INSTALL_INCLUDE = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/install_skills_to_agents.yml"
)

NATIVE_SKILL_TASKS = {
    "Install repository skills for Codex CLI": (
        "codex",
        "df12.agent_configs.codex_cli_skill_repos",
    ),
    "Install repository skills for Claude Code": (
        "claude",
        "df12.agent_configs.claude_code_skill_repos",
    ),
    "Install repository skills for Cursor CLI": (
        "cursor",
        "df12.agent_configs.cursor_cli_skill_repos",
    ),
    "Install repository skills for Factory Droid": (
        "factory_droid",
        "df12.agent_configs.factory_droid_skill_repos",
    ),
    "Install repository skills for goose": (
        "goose",
        "df12.agent_configs.goose_skill_repos",
    ),
}


def _native_task(
    name: str, module_name: str
) -> tuple[dict[str, object], dict[str, object]]:
    """Return one repository module task and its arguments."""
    task = find_yaml_task(load_yaml_tasks(AGENT_TOOLS_TASKS), name)
    module = task.get(module_name)
    assert isinstance(module, dict), f"{name} must invoke {module_name}"
    return task, typ.cast("dict[str, object]", module)


def test_native_repository_modules_keep_paths_and_agent_eligibility() -> None:
    """Gate one native module call per agent and pass its effective settings."""
    expected_when = [
        "skill_agent.enabled | default(false) | bool",
        "skill_agent.copy_allowed | default(true) | bool",
    ]
    common_args = {
        "path": "{{ skill_agent.skills_dir }}",
        "repositories": "{{ skill_agent.skill_repositories }}",
        "cache_dir": "{{ ansible_env.HOME }}/.cache/agent-skills-git",
        "cache_max_age": "{{ agent_tools_skill_cache_max_age }}",
        "conflict": "{{ agent_tools_skill_conflict }}",
    }

    for task_name, (agent_name, module_name) in NATIVE_SKILL_TASKS.items():
        task, module = _native_task(task_name, module_name)
        assert {key: module[key] for key in common_args} == common_args, (
            f"{task_name} must pass its path, repository list and cache policy"
        )
        assert task["when"] == expected_when, (
            f"{task_name} must preserve both catalogue eligibility guards"
        )
        assert "loop" not in task and "with_items" not in task, (
            f"{task_name} must call the repository module once for the agent"
        )
        task_vars = typ.cast("dict[str, object]", task["vars"])
        selector = typ.cast("str", task_vars["skill_agent"])
        assert "agent_tools_skill_agents" in selector, (
            "Native adapters must select from the resolved agent policies"
        )
        assert "selectattr('name', 'equalto', '" + agent_name + "')" in selector, (
            "Each native adapter must select its own catalogue agent"
        )
        assert "first | default({})" in selector, (
            "Missing catalogue agents must safely resolve to an empty policy"
        )


def test_shared_root_modules_coordinate_only_matching_eligible_peers() -> None:
    """Ask the module to share ownership only with eligible matching entries."""
    expected_owner_expression = (
        "{{ agent_tools_skill_agents"
        " | selectattr('eligible')"
        " | selectattr('skills_dir', 'equalto', skill_agent.skills_dir)"
        " | selectattr('skill_repositories', 'equalto', skill_agent.skill_repositories)"
        " | map(attribute='name')"
        " | reject('equalto', skill_agent.name)"
        " | list }}"
    )

    for task_name, (_, module_name) in NATIVE_SKILL_TASKS.items():
        _, module = _native_task(task_name, module_name)
        owner_expression = typ.cast("str", module["coordinated_owners"])
        assert " ".join(owner_expression.split()) == expected_owner_expression, (
            f"{task_name} must coordinate only matching eligible peers"
        )


def test_deepseek_module_keeps_its_browser_only_scope_and_private_mode() -> None:
    """Keep DeepSeek on its separate agent-browser-only native directory."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    directory = find_yaml_task(
        tasks, "Ensure DeepSeek skill directory exists for agent-browser"
    )
    file_args = typ.cast("dict[str, object]", directory["ansible.builtin.file"])
    assert file_args == {
        "path": "{{ ansible_env.HOME }}/.deepseek/skills",
        "state": "directory",
        "mode": "0700",
    }, "DeepSeek skills must retain their native private directory"

    task, module = _native_task(
        "Install repository skills for DeepSeek-TUI",
        "df12.agent_configs.deepseek_tui_skill_repos",
    )
    assert module["path"] == "{{ ansible_env.HOME }}/.deepseek/skills", (
        "DeepSeek publication must target its native skills directory"
    )
    assert module["repositories"] == "{{ agent_tools_deepseek_skill_repositories }}", (
        "DeepSeek must receive its separately restricted repository list"
    )
    assert module["cache_dir"] == "{{ ansible_env.HOME }}/.cache/agent-skills-git", (
        "DeepSeek must share the managed-user repository cache"
    )
    assert module["cache_max_age"] == "{{ agent_tools_skill_cache_max_age }}", (
        "DeepSeek must apply the role cache freshness policy"
    )
    assert module["conflict"] == "{{ agent_tools_skill_conflict }}", (
        "DeepSeek must apply the role adoption policy"
    )
    assert "when" not in task, (
        "the existing DeepSeek publication policy is its restricted repository "
        "list, with directory creation retained unconditionally"
    )


def test_skill_task_count_is_constant_and_discovery_stays_in_modules() -> None:
    """Keep six module entrypoints independent of repository pack counts."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    module_tasks = [
        task
        for task in tasks
        if any(
            isinstance(module_name, str) and module_name.endswith("_skill_repos")
            for module_name in task
        )
    ]
    assert len(module_tasks) == 6, (
        "Skill installation must use exactly six native module tasks"
    )
    assert not any("ansible.builtin.find" in task for task in tasks), (
        "the role must not launch remote discovery for individual skill packs"
    )
    assert not any(
        task.get("ansible.builtin.include_tasks") == "install_skills_to_agents.yml"
        for task in tasks
    ), "Repository packs must no longer use the per-skill task include"
    assert not any(
        isinstance(task.get("ansible.builtin.copy"), dict)
        and "skill" in str(task["ansible.builtin.copy"])
        for task in tasks
    ), "the role must not copy repository-sourced packs one at a time"
    assert not AGENT_TOOLS_INSTALL_INCLUDE.exists(), (
        "The obsolete per-skill installation include must be deleted"
    )


def test_cursor_check_mode_guard_still_uses_the_precomputed_catalogue_flag() -> None:
    """Retain Cursor's check-mode guard while routing publication through a module."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    agents = typ.cast("list[dict[str, object]]", defaults["agent_tools_agents"])
    cursor = next(agent for agent in agents if agent["name"] == "cursor")
    assert cursor["enabled"] is True, (
        "Cursor must retain its default enabled catalogue entry"
    )
    assert cursor["copy_allowed"] == "{{ agent_tools_cursor_copy_allowed }}", (
        "Cursor must use the precomputed publication permission"
    )
    copy_allowed = typ.cast("str", defaults["agent_tools_cursor_copy_allowed"])
    assert "agent_tools_cursor_skills_directory.stat.isdir" in copy_allowed, (
        "Cursor check-mode permission must inspect its existing skills directory"
    )
    assert "not ansible_check_mode" in copy_allowed, (
        "Cursor publication must retain the normal-run check-mode guard"
    )

    task, _ = _native_task(
        "Install repository skills for Cursor CLI",
        "df12.agent_configs.cursor_cli_skill_repos",
    )
    assert task["when"] == [
        "skill_agent.enabled | default(false) | bool",
        "skill_agent.copy_allowed | default(true) | bool",
    ], "Cursor module execution must apply enablement and copy permission"
