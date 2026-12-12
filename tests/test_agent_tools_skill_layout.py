"""Contracts for agent_tools skill and Codex configuration layout."""

import typing as typ
from pathlib import Path

import yaml
from test_yaml_task_utils import load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
CODEX_CONFIG_DIR = "{{ ansible_env.HOME }}/.codex"


def _load_agent_tools_agents() -> list[dict[str, object]]:
    """Return the agent_tools_agents catalogue from defaults/main.yml."""
    defaults = yaml.safe_load(AGENT_TOOLS_DEFAULTS.read_text(encoding="utf-8"))
    assert isinstance(defaults, dict), "defaults/main.yml must contain a YAML mapping"
    return typ.cast("list[dict[str, object]]", defaults["agent_tools_agents"])


def _file_module_path(task: dict[str, object]) -> str | None:
    """Return the path an `ansible.builtin.file` task targets, if any."""
    match task.get("ansible.builtin.file"):
        case {"path": str() as path}:
            return path
        case _:
            return None


def test_codex_agent_routes_skills_to_shared_agents_root() -> None:
    """Verify Codex installs skills to the shared `~/.agents/skills` root.

    Codex and goose deliberately share `~/.agents/skills`. Pin the Codex
    destination here alongside the Molecule manifest owner checks, so a
    catalogue regression cannot be hidden by the other agent's shared root.
    """
    agents = _load_agent_tools_agents()
    codex = next((agent for agent in agents if agent["name"] == "codex"), None)
    assert codex is not None, "codex agent entry must be present in the catalogue"
    assert codex["skills_dir"] == "{{ ansible_env.HOME }}/.agents/skills", (
        "codex must install skills to the shared ~/.agents/skills root, "
        f"found {codex['skills_dir']!r}"
    )


def test_native_skill_paths_remain_in_the_agent_catalogue() -> None:
    """Keep each module destination aligned with its agent's native directory."""
    agents = _load_agent_tools_agents()
    expected_paths = {
        "codex": "{{ ansible_env.HOME }}/.agents/skills",
        "claude": "{{ ansible_env.HOME }}/.claude/skills",
        "cursor": "{{ ansible_env.HOME }}/.cursor/skills",
        "factory_droid": "{{ ansible_env.HOME }}/.factory/skills",
        "goose": "{{ ansible_env.HOME }}/.agents/skills",
    }
    actual_paths = {
        typ.cast("str", agent["name"]): agent["skills_dir"] for agent in agents
    }
    assert actual_paths == expected_paths, (
        "repository modules must keep the existing per-agent skill roots, "
        f"found {actual_paths!r}"
    )


def test_enabled_skill_directories_keep_the_catalogue_loop() -> None:
    """Create native roots according to the existing agent enablement policy."""
    task = next(
        task
        for task in load_yaml_tasks(AGENT_TOOLS_TASKS)
        if task.get("name") == "Ensure skills directories exist for all enabled agents"
    )
    file_args = typ.cast("dict[str, object]", task["ansible.builtin.file"])

    assert file_args["path"] == "{{ agent.skills_dir }}", (
        "Enabled root creation must use the catalogue skills directory"
    )
    assert task["loop"] == "{{ agent_tools_agents }}", (
        "Native directory creation must retain the agent catalogue loop"
    )
    assert task["when"] == "agent.enabled | default(true) | bool", (
        "Native roots must be created only for enabled agents"
    )


def test_codex_config_directory_is_created_before_agents_md() -> None:
    """Verify ~/.codex is created before the Codex AGENTS.md copy.

    Routing Codex skills to `~/.agents/skills` stopped the skills-directory
    loop from creating `~/.codex` as a side effect, which broke the
    unconditional AGENTS.md copy. Assert that the explicit directory task
    exists, precedes the copy, targets `~/.codex`, is the sole task creating
    that directory, and stays unconditional, since the copy it enables runs
    whenever the caller supplies instructions.
    """
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    names = [task.get("name") for task in tasks]
    mkdir_name = "Ensure Codex config directory exists"
    copy_name = "Install Codex agent instructions"
    assert mkdir_name in names, (
        f"{mkdir_name!r} must exist so the Codex AGENTS.md copy has a target "
        "directory once skills no longer land under ~/.codex"
    )
    assert copy_name in names, f"{copy_name!r} task must exist"
    assert names.index(mkdir_name) < names.index(copy_name), (
        f"{mkdir_name!r} must run before {copy_name!r}"
    )

    mkdir_task = tasks[names.index(mkdir_name)]
    assert _file_module_path(mkdir_task) == CODEX_CONFIG_DIR, (
        "the Codex config directory task must target ~/.codex"
    )

    # The directory task must stay unconditional. The AGENTS.md copy that
    # depends on it is guarded only by the caller supplying instructions, so
    # gating the directory reintroduces the "Destination directory
    # /root/.codex does not exist" failure.
    assert "when" not in mkdir_task, (
        f"{mkdir_name!r} must remain unconditional so the directory always "
        f"exists before {copy_name!r} copies into it"
    )
    codex_dir_tasks = [
        task.get("name")
        for task in tasks
        if _file_module_path(task) == CODEX_CONFIG_DIR
    ]
    assert codex_dir_tasks == [mkdir_name], (
        f"~/.codex must have exactly one creating task, found {codex_dir_tasks!r}"
    )


def test_agent_instructions_deploy_to_every_managed_destination() -> None:
    """Install the shared instruction source for every managed agent."""
    expected_destinations = {
        "{{ ansible_env.HOME }}/.codex/AGENTS.md",
        "{{ ansible_env.HOME }}/.claude/CLAUDE.md",
        "{{ ansible_env.HOME }}/.factory/AGENTS.md",
    }
    copies = {}
    for task in load_yaml_tasks(AGENT_TOOLS_TASKS):
        match task.get("ansible.builtin.copy"):
            case {
                "src": "{{ agent_tools_agent_instructions_src }}",
                "dest": str() as dest,
            }:
                copies[dest] = typ.cast(
                    "dict[str, object]", task["ansible.builtin.copy"]
                )
            case _:
                continue

    assert set(copies) == expected_destinations, (
        "every managed agent instruction destination must receive the shared "
        f"instruction source; found {sorted(copies)!r}"
    )
    unexpected_modes = {
        dest: args.get("mode")
        for dest, args in copies.items()
        if args.get("mode") != "0644"
    }
    assert not unexpected_modes, (
        "shared agent instructions must remain world-readable and immutable "
        f"by non-owners; unexpected modes={unexpected_modes!r}"
    )
