"""Unit tests for DeepSeek-TUI skill placement and metadata."""

from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import deepseek_tui_skill
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)


def _assert_project_skill_uses_workspace_path(tmp_path: Path) -> Path:
    """Check project-scope defaults and return the fixture repository path."""
    project_dir = tmp_path / "repo"
    project_dir.mkdir()

    project_result = run_module(
        deepseek_tui_skill,
        {
            "name": "Repository reviewer",
            "scope": "project",
            "project_dir": str(project_dir),
            "description": "Review this repository.",
            "body": "Read AGENTS.md first.",
        },
    )

    expected_dir = project_dir / ".agents" / "skills" / "repository-reviewer"
    assert project_result["directory"] == str(expected_dir), (
        "expected project_result['directory'] to equal str(expected_dir)"
    )
    assert (
        (expected_dir / "SKILL.md")
        .read_text()
        .startswith(
            '---\nname: "Repository reviewer"\ndescription: "Review this repository."'
        )
    ), (
        "test_deepseek_tui_skill_resolves_workspace_preferred_path_and_scopes: the contract assertion must hold"
    )
    return project_dir


def test_deepseek_tui_skill_resolves_workspace_preferred_path_and_scopes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify DeepSeek-TUI skill path resolution and removal semantics."""
    project_dir = _assert_project_skill_uses_workspace_path(tmp_path)

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    user_result = run_module(
        deepseek_tui_skill,
        {
            "name": "User reviewer",
            "scope": "user",
            "description": "Review user-scoped changes.",
        },
    )

    expected_user_dir = home / ".deepseek" / "skills" / "user-reviewer"
    assert user_result["directory"] == str(expected_user_dir), (
        "expected user_result['directory'] to equal str(expected_user_dir)"
    )
    assert expected_user_dir.is_dir(), "expected expected_user_dir to be a directory"
    assert (expected_user_dir / "SKILL.md").is_file(), (
        "expected expected_user_dir / 'SKILL.md' to be a file"
    )

    explicit_dir = tmp_path / "explicit-skill-dir"

    explicit_result = run_module(
        deepseek_tui_skill,
        {
            "name": "Explicit reviewer",
            "path": str(explicit_dir),
            "scope": "project",
            "project_dir": str(project_dir),
            "description": "Review explicitly scoped changes.",
            "extra_files": {"references/checklist.md": "Check support files.\n"},
        },
    )

    assert explicit_result["directory"] == str(explicit_dir), (
        "expected explicit_result['directory'] to equal str(explicit_dir)"
    )
    assert explicit_dir.is_dir(), "expected explicit_dir to be a directory"
    assert (explicit_dir / "SKILL.md").is_file(), (
        "expected explicit_dir / 'SKILL.md' to be a file"
    )
    assert (explicit_dir / "references" / "checklist.md").is_file(), (
        "expected explicit_dir / 'references' / 'checklist.md' to be a file"
    )

    absent_result = run_module(
        deepseek_tui_skill,
        {
            "name": "Explicit reviewer",
            "path": str(explicit_dir),
            "state": "absent",
        },
    )

    assert absent_result["changed"] is True, (
        "expected absent_result['changed'] to be True"
    )
    assert absent_result["state_transition"] == "removed", (
        "expected absent_result['state_transition'] to equal 'removed'"
    )
    assert not explicit_dir.exists(), "expected explicit_dir not to exist"


def test_deepseek_tui_skill_metadata_cannot_override_managed_frontmatter(
    tmp_path: Path,
) -> None:
    """Verify DeepSeek-TUI skill metadata cannot override managed front matter."""
    path = tmp_path / "skills" / "repo-reviewer"

    result = run_module(
        deepseek_tui_skill,
        {
            "path": str(path),
            "name": "Repo reviewer",
            "description": "Review repository changes.",
            "metadata": {
                "name": "Injected name",
                "description": "Injected description.",
                "owner": "release",
            },
        },
    )

    assert result["changed"] is True, "expected result['changed'] to be True"
    rendered = (path / "SKILL.md").read_text()
    # Keep focused managed-field checks; a snapshot would lock unrelated content.
    # See site issue 281.
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert 'name: "Repo reviewer"' in rendered, (
        "expected rendered to contain 'name: \"Repo reviewer\"'"
    )
    assert 'description: "Review repository changes."' in rendered, (
        "expected rendered to contain 'description: \"Review repository changes.\"'"
    )
    assert 'owner: "release"' in rendered, (
        "expected rendered to contain 'owner: \"release\"'"
    )
    assert "Injected name" not in rendered, (
        "expected rendered not to contain 'Injected name'"
    )
    assert "Injected description." not in rendered, (
        "expected rendered not to contain 'Injected description.'"
    )
