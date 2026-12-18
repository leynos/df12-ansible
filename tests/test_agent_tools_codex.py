"""Regression tests for Codex CLI configuration contracts in agent_tools.

Checks that the agent_tools role configures Codex CLI goals and per-subagent
model parameters through the df12.agent_configs collection modules, while
leaving Codex's multi-agent metadata visibility preference unmanaged. Uses
ansible_test_utils.extract_task to slice each task block out of the role's main
task file and inspects the resulting YAML body.
"""

from ansible_test_utils import extract_task
from conftest import AGENT_TOOLS_TASKS


def test_codex_goals_feature_uses_toml_module() -> None:
    """Verify Codex goals are enabled through the TOML module."""
    content = AGENT_TOOLS_TASKS.read_text()
    task = extract_task(content, "Enable Codex goals feature")
    assert all(
        fragment in task
        for fragment in (
            "df12.agent_configs.toml_file",
            'path: "{{ ansible_env.HOME }}/.codex/config.toml"',
            "key: features.goals",
            "value: true",
            "mode: '0600'",
        )
    ), "Required fragments must be present"


def test_codex_config_directory_is_private() -> None:
    """Verify ~/.codex is created owner-only, as the config can hold credentials."""
    content = AGENT_TOOLS_TASKS.read_text(encoding="utf-8")
    task = extract_task(content, "Ensure Codex config directory exists")
    assert "mode: '0700'" in task, "~/.codex must be 0700"
    assert "mode: '0755'" not in task, "~/.codex must not be world-readable"


def test_codex_multi_agent_v2_preferences_are_unmanaged() -> None:
    """Verify provisioning leaves the user's multi-agent v2 preferences alone."""
    content = AGENT_TOOLS_TASKS.read_text(encoding="utf-8")

    for setting in (
        "features.multi_agent_v2.hide_spawn_agent_metadata",
        "features.multi_agent_v2.tool_namespace",
    ):
        assert setting not in content, (
            f"agent_tools must not override the user's Codex setting {setting}"
        )


# The Scribe Codex subagent contract now lives in the public
# agent-helper-scripts repository (tests/test_subagent_definitions.py),
# beside the canonical agents/subagents.yml manifest. The old inline-loop
# variant assumed `task["loop"]` was a list literal, which stopped holding
# once the role moved to the manifest-driven loop expression.
