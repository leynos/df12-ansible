"""Describe supported repository adapters and their complete destination matrix."""

from __future__ import annotations

import dataclasses
from types import ModuleType

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_skill_repos,
    codex_cli_skill_repos,
    cursor_cli_skill_repos,
    deepseek_tui_skill_repos,
    factory_droid_skill_repos,
    goose_skill_repos,
)


@dataclasses.dataclass(frozen=True, slots=True)
class AgentCase:
    """Native path and owner contract for one repository module adapter.

    Attributes
    ----------
    module : ModuleType
        Actual Ansible module entry point exercised by the existing harness.
    user_root : str
        Native skill directory relative to the managed user's home.
    project_root : str
        Native skill directory relative to a selected project.
    owner : str
        Default manifest owner identifier for the supported integration.
    """

    module: ModuleType
    user_root: str
    project_root: str
    owner: str


AGENT_CASES = [
    pytest.param(
        AgentCase(codex_cli_skill_repos, ".agents/skills", ".agents/skills", "codex"),
        id="codex",
    ),
    pytest.param(
        AgentCase(
            claude_code_skill_repos, ".claude/skills", ".claude/skills", "claude"
        ),
        id="claude",
    ),
    pytest.param(
        AgentCase(cursor_cli_skill_repos, ".cursor/skills", ".cursor/skills", "cursor"),
        id="cursor",
    ),
    pytest.param(
        AgentCase(goose_skill_repos, ".agents/skills", ".agents/skills", "goose"),
        id="goose",
    ),
    pytest.param(
        AgentCase(
            factory_droid_skill_repos,
            ".factory/skills",
            ".factory/skills",
            "factory_droid",
        ),
        id="droid",
    ),
    pytest.param(
        AgentCase(
            deepseek_tui_skill_repos,
            ".deepseek/skills",
            ".agents/skills",
            "deepseek_tui",
        ),
        id="deepseek",
    ),
]

DESTINATION_CASES = [
    pytest.param((scope, layout), id=f"{scope}-{layout}")
    for scope in ("user", "project", "explicit")
    for layout in ("skills", "skill")
]
