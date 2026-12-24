"""Contracts for repository-based skills, helper scripts, and agent instructions."""

import typing as typ
from pathlib import Path

from ansible_test_utils import extract_task
from conftest import AGENT_TOOLS_TASKS
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
HELPER_REPOSITORY_URL = "https://github.com/leynos/agent-helper-scripts.git"
AGENT_BROWSER_URL = "https://github.com/vercel-labs/agent-browser.git"


def repository_catalogue(
    defaults: dict[str, object], key: str = "agent_tools_skill_repositories"
) -> list[dict[str, object]]:
    """Return the named repository catalogue after checking its shape."""
    repositories = defaults[key]
    assert isinstance(repositories, list), f"{key} must be a list"
    assert all(isinstance(item, dict) for item in repositories), (
        f"each {key} entry must be a mapping"
    )
    return typ.cast("list[dict[str, object]]", repositories)


def test_helper_executable_directory_exists_before_copy_task() -> None:
    """Verify the helper executable directory is created before copying files."""
    content = AGENT_TOOLS_TASKS.read_text(encoding="utf-8")
    directory_task = extract_task(
        content, "Ensure ~/.local/bin directory exists for helper executables"
    )

    assert content.index(
        "- name: Ensure ~/.local/bin directory exists for helper executables"
    ) < content.index("- name: Install agent-helper-scripts helper executables"), (
        "agent_tools must create ~/.local/bin before copying helper executables"
    )
    expected_directory_fragments = (
        'path: "{{ ansible_env.HOME }}/.local/bin"',
        "state: directory",
        'owner: "{{ agent_tools_user }}"',
        'group: "{{ agent_tools_user }}"',
        "mode: '0755'",
    )
    missing_fragments = tuple(
        fragment
        for fragment in expected_directory_fragments
        if fragment not in directory_task
    )
    assert not missing_fragments, (
        "agent_tools must configure ~/.local/bin with the expected ownership "
        f"and mode; missing={missing_fragments!r}"
    )


def test_public_repository_clone_catalogue_contains_only_helper_checkout() -> None:
    """Keep the scripts and manifest checkout behind its existing clone gate."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    repositories = repository_catalogue(defaults, "agent_tools_public_repositories")
    assert repositories == [
        {
            "repo": HELPER_REPOSITORY_URL,
            "dest": "{{ agent_tools_repos.agent_helper }}",
            "version": "main",
        }
    ], "only agent-helper-scripts should remain in the remote clone catalogue"
    assert defaults["agent_tools_repos"] == {
        "agent_helper": "{{ agent_tools_git_root }}/agent-helper-scripts"
    }, "agent_tools_repos should retain only the helper checkout"

    clone_task = find_yaml_task(
        load_yaml_tasks(AGENT_TOOLS_TASKS), "Clone agent_tools public repositories"
    )
    git_args = typ.cast("dict[str, object]", clone_task["ansible.builtin.git"])
    assert git_args["repo"] == "{{ item.repo }}", (
        "Helper cloning must use the catalogue repository URL"
    )
    assert git_args["dest"] == "{{ item.dest }}", (
        "Helper cloning must use the catalogue checkout destination"
    )
    assert git_args["version"] == "{{ item.version | default('HEAD') }}", (
        "Helper cloning must retain the configured ref with HEAD fallback"
    )
    assert clone_task["loop"] == "{{ agent_tools_public_repositories }}", (
        "Cloning must iterate only the reduced public repository catalogue"
    )
    assert clone_task["when"] == "agent_tools_clone_remote_repos | bool", (
        "Helper cloning must apply the existing remote-clone feature flag"
    )


def test_role_publishes_no_skill_repositories_by_default() -> None:
    """Keep the owner's skill catalogue out of the role's defaults."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)

    assert defaults["agent_tools_skill_repositories"] == [], (
        "the role must not choose skill repositories for its caller"
    )
    assert defaults["agent_tools_deepseek_skill_repositories"] == [], (
        "the role must not choose DeepSeek's skill repositories for its caller"
    )
    assert not defaults["agent_tools_agent_instructions_src"], (
        "the role must not install agent instructions unless the caller names a file"
    )


def test_markdown_helper_shims_are_installed_as_executables() -> None:
    """Verify Markdown helper shims are copied as executable commands."""
    task = find_yaml_task(
        load_yaml_tasks(AGENT_TOOLS_TASKS),
        "Install agent-helper-scripts helper executables",
    )
    copy_args = typ.cast("dict[str, object]", task["ansible.builtin.copy"])

    assert copy_args["src"] == "{{ agent_tools_repos.agent_helper }}/{{ item }}", (
        "Helper executables must come from the retained helper checkout"
    )
    assert copy_args["dest"] == "{{ ansible_env.HOME }}/.local/bin/{{ item }}", (
        "Helper executables must be published into the managed-user local bin"
    )
    assert copy_args["mode"] == "0700", (
        "Installed helper executables must retain private executable mode"
    )
    assert task["loop"] == "{{ agent_tools_helper_executables }}", (
        "the helper names must have one owner"
    )
    role_vars = load_yaml_mapping(AGENT_TOOLS_DEFAULTS.parents[1] / "vars/main.yml")
    assert role_vars["agent_tools_helper_executables"] == [
        "get-pr",
        "get-project",
        "markdownlint",
        "mdformat-all",
        "notdeadyet",
    ], "agent_tools must install exactly the five documented helper executables"


def test_folded_in_repositories_are_not_separate_clone_targets() -> None:
    """Do not clone repositories whose packs now ship in the helper checkout."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    repos = typ.cast("dict[str, object]", defaults["agent_tools_repos"])
    assert not {"nextest_skill", "vidai_mock_skill"} & repos.keys(), (
        "Folded helper packs must not retain separate checkout overrides"
    )

    public_repositories = repository_catalogue(
        defaults, "agent_tools_public_repositories"
    )
    declared_urls = {item["repo"] for item in public_repositories}
    assert declared_urls == {HELPER_REPOSITORY_URL}, (
        "The remote clone catalogue must contain only the helper repository"
    )

    task_names = [
        name
        for task in load_yaml_tasks(AGENT_TOOLS_TASKS)
        if isinstance(name := task.get("name"), str)
    ]
    assert not [name for name in task_names if "nextest" in name or "vidai" in name], (
        "Folded nextest and vidai packs must not have separate install tasks"
    )


def test_context_pack_is_not_installed_by_piping_curl_to_shell() -> None:
    """Verify context_pack installer uses separate download and execute steps."""
    install_task = extract_task(
        AGENT_TOOLS_TASKS.read_text(), "Install context_pack tool"
    )

    assert "| bash" not in install_task, (
        "The context-pack installer must not pipe downloaded content to bash"
    )
    assert "| sh" not in install_task, (
        "The context-pack installer must not pipe downloaded content to sh"
    )


def test_context_pack_install_guard_matches_upstream_binary() -> None:
    """Guard installer reruns by the executable clients invoke."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    install_task = find_yaml_task(tasks, "Install context_pack tool")
    command_args = typ.cast(
        "dict[str, object]", install_task["ansible.builtin.command"]
    )
    binary_path = "{{ ansible_env.HOME }}/.local/bin/mcp-context-pack"

    assert command_args["creates"] == binary_path, (
        "The installer creates guard must match the context-pack executable"
    )
    report_task = find_yaml_task(tasks, "Report context_pack installation result")
    debug_args = typ.cast("dict[str, str]", report_task["ansible.builtin.debug"])
    assert f"path={binary_path}" in debug_args["msg"], (
        "The installation report must name the guarded context-pack executable"
    )
