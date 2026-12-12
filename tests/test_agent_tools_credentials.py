"""Repository URL and credential-boundary contracts for agent_tools."""

import typing as typ
from pathlib import Path

from test_yaml_task_utils import load_yaml_mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)


def test_agent_tools_does_not_manage_github_private_repo_credentials() -> None:
    """Verify agent_tools does not provision GitHub SSH credentials for agents."""
    content = AGENT_TOOLS_TASKS.read_text(encoding="utf-8")
    defaults_content = AGENT_TOOLS_DEFAULTS.read_text(encoding="utf-8")

    forbidden_fragments = (
        "agent_tools_manage_private_repo_access",
        "agent_tools_install_private_repo_skills",
        "ssh_key_stat",
        "id_ed25519",
        "ssh-public-keys",
        "@github.com:",
        "key_file:",
    )
    for fragment in forbidden_fragments:
        assert fragment not in content, (
            f"agent_tools must not contain GitHub credential flow fragment {fragment!r}"
        )
        assert fragment not in defaults_content, (
            f"agent_tools defaults must not expose GitHub credential fragment {fragment!r}"
        )


def test_only_the_helper_checkout_remains_in_the_clone_catalogue() -> None:
    """Keep the role's own clone catalogue to the public helper checkout."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    clones = typ.cast(
        "list[dict[str, object]]", defaults["agent_tools_public_repositories"]
    )

    assert [repository["repo"] for repository in clones] == [
        "https://github.com/leynos/agent-helper-scripts.git"
    ], "only the helper checkout should remain in the clone catalogue"
    assert defaults["agent_tools_skill_repositories"] == [], (
        "the role must not choose skill repositories for its caller"
    )
