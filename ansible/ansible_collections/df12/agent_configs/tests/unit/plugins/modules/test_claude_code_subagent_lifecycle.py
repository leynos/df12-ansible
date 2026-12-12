"""Lifecycle unit tests for the claude_code_subagent module.

Cover present-state writes, idempotent reruns, absent-state removal,
check-mode planning, scope and slug resolution, and the optional
``tools`` omission. Validation and pure-helper contract tests live in
sibling modules.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import yaml
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_subagent,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.conftest import (
    _wyvern_args,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)

if typ.TYPE_CHECKING:
    import pytest


def test_present_writes_markdown_with_managed_frontmatter(tmp_path: Path) -> None:
    """Present-state writes a Markdown file whose front matter is well formed."""
    target = tmp_path / "wyvern.md"
    result = run_module(claude_code_subagent, _wyvern_args(target))

    assert result["changed"] is True, (
        f"expected changed=True on first write, got {result['changed']!r}"
    )
    assert result["path"] == str(target), "expected result['path'] to equal str(target)"
    assert result["scope"] == "user", "expected result['scope'] to equal 'user'"
    assert result["slug"] == "wyvern", "expected result['slug'] to equal 'wyvern'"
    assert result["name"] == "wyvern", "expected result['name'] to equal 'wyvern'"

    rendered = target.read_text(encoding="utf-8")
    assert rendered.startswith("---\n"), "front matter must open with --- delimiter"
    # Keep focused managed-field checks; a snapshot would lock unrelated prose.
    # See site issue 281.
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert 'name: "wyvern"' in rendered, (
        "expected rendered to contain 'name: \"wyvern\"'"
    )
    assert "description:" in rendered, "expected rendered to contain 'description:'"
    assert 'model: "sonnet"' in rendered, (
        "expected rendered to contain 'model: \"sonnet\"'"
    )
    assert '  - "Read"' in rendered, "expected rendered to contain ' - \"Read\"'"
    assert '  - "Grep"' in rendered, "expected rendered to contain ' - \"Grep\"'"
    assert '  - "Glob"' in rendered, "expected rendered to contain ' - \"Glob\"'"
    assert rendered.rstrip().endswith("You are wyvern, a fast reconnaissance agent."), (
        "the Markdown body must appear after the front matter"
    )

    # Managed keys must precede operator-supplied extras in the front matter.
    name_position = rendered.index("name:")
    description_position = rendered.index("description:")
    model_position = rendered.index("model:")
    tools_position = rendered.index("tools:")
    assert name_position < description_position < model_position < tools_position, (
        "managed keys must render in name/description/model/tools order"
    )


def test_present_is_idempotent(tmp_path: Path) -> None:
    """A second run with identical arguments reports changed=False."""
    target = tmp_path / "wyvern.md"
    run_module(claude_code_subagent, _wyvern_args(target))
    rerun = run_module(claude_code_subagent, _wyvern_args(target))
    assert rerun["changed"] is False, (
        f"expected idempotent rerun changed=False, got {rerun['changed']!r}"
    )


def test_mcp_server_grants_render_and_rerun_idempotently(tmp_path: Path) -> None:
    """Rendered MCP grants retain declaration order and reach a fixed point."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args["extra_frontmatter"] = {
        "mcpServers": ["context_pack", {"codegraph": {"command": "codegraph-mcp"}}]
    }

    first_run = run_module(claude_code_subagent, args)
    frontmatter = yaml.safe_load(target.read_text(encoding="utf-8").split("---", 2)[1])
    rerun = run_module(claude_code_subagent, args)

    assert first_run["changed"] is True, (
        "the first render must create the subagent file"
    )
    assert frontmatter["tools"] == [
        "Read",
        "Grep",
        "Glob",
        "mcp__context_pack__*",
        "mcp__codegraph__*",
    ], "rendered tools must append both MCP grants in declaration order"
    assert frontmatter["mcpServers"] == args["extra_frontmatter"]["mcpServers"], (
        "rendering derived grants must preserve mcpServers front matter"
    )
    assert rerun["changed"] is False, "the second render must be idempotent"


def test_mcp_server_grants_are_derived_in_check_mode(tmp_path: Path) -> None:
    """Check mode detects a missing derived grant without writing the file."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args["extra_frontmatter"] = {"mcpServers": ["context_pack"]}
    run_module(claude_code_subagent, args)
    baseline = target.read_text(encoding="utf-8").replace(
        '  - "mcp__context_pack__*"\n', ""
    )
    assert "mcp__context_pack__*" not in baseline, "baseline must lack the grant"
    target.write_text(baseline, encoding="utf-8")
    args["_ansible_check_mode"] = True

    result = run_module(claude_code_subagent, args)

    assert result["changed"] is True, (
        "check mode must report the missing grant as changed"
    )
    assert target.read_text(encoding="utf-8") == baseline, (
        "check mode must not modify the subagent file"
    )


def test_absent_removes_existing_file(tmp_path: Path) -> None:
    """Absent-state removes a previously written subagent file."""
    target = tmp_path / "wyvern.md"
    run_module(claude_code_subagent, _wyvern_args(target))
    absent = run_module(
        claude_code_subagent,
        {"name": "wyvern", "path": str(target), "state": "absent"},
    )
    assert absent["changed"] is True, "expected absent['changed'] to be True"
    assert not target.exists(), "absent state must remove the subagent file"


def test_absent_is_idempotent_when_file_missing(tmp_path: Path) -> None:
    """Absent-state on a missing file reports changed=False without erroring."""
    target = tmp_path / "wyvern.md"
    absent = run_module(
        claude_code_subagent,
        {"name": "wyvern", "path": str(target), "state": "absent"},
    )
    assert absent["changed"] is False, "expected absent['changed'] to be False"


def test_check_mode_reports_change_without_writing(tmp_path: Path) -> None:
    """Check mode reports the planned write without creating the file."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args["_ansible_check_mode"] = True
    result = run_module(claude_code_subagent, args)
    assert result["changed"] is True, "expected result['changed'] to be True"
    assert not target.exists(), "check mode must not create the subagent file"


def test_project_scope_resolves_under_project_dir(tmp_path: Path) -> None:
    """scope=project writes under <project_dir>/.claude/agents/<slug>.md."""
    project_dir = tmp_path / "repo"
    project_dir.mkdir()
    args = _wyvern_args(tmp_path / "unused.md")
    args.pop("path")
    args["scope"] = "project"
    args["project_dir"] = str(project_dir)

    result = run_module(claude_code_subagent, args)
    expected = project_dir / ".claude" / "agents" / "wyvern.md"
    assert result["path"] == str(expected), (
        "expected result['path'] to equal str(expected)"
    )
    assert expected.is_file(), "project scope must materialise the subagent file"


def test_slug_overrides_derived_filename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit slug overrides the slugify(name) default."""
    args = _wyvern_args(tmp_path / "ignored.md")
    args.pop("path")
    args["slug"] = "reconnaissance"
    args["scope"] = "user"

    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    run_module(claude_code_subagent, args)
    assert (home / ".claude" / "agents" / "reconnaissance.md").is_file(), (
        "expected home / '.claude' / 'agents' / 'reconnaissance.md' to be a file"
    )


def test_tools_omitted_when_not_provided(tmp_path: Path) -> None:
    """Front matter omits the tools key when the operator does not provide it."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args.pop("tools")
    run_module(claude_code_subagent, args)
    rendered = target.read_text(encoding="utf-8")
    assert "tools:" not in rendered, (
        "tools key must be omitted when no value is supplied"
    )
