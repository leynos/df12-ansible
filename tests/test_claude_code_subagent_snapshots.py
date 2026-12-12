"""Snapshot tests for generated Claude Code subagent Markdown files."""

from __future__ import annotations

import collections.abc as cabc
import typing as typ
from pathlib import Path

import pytest
import yaml
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_subagent,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_module_runner import run_module
from subagent_manifest import load_provider, load_subagent_entry

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
        _ModuleEntryPoint,
    )
    from syrupy.assertion import SnapshotAssertion


def _wyvern_args(target: Path) -> dict[str, object]:
    """Return the canonical wyvern Claude subagent arguments."""
    return {
        "name": "wyvern",
        "path": str(target),
        "description": (
            "Fast reconnaissance sub-agent for read-heavy exploration, file "
            "triage, and concise summaries. Use when speed matters more than "
            "deep reasoning or code edits."
        ),
        "prompt": (
            "You are wyvern, a fast reconnaissance agent.\n\n"
            "Your responsibilities:\n"
            "- explore the codebase quickly\n"
            "- identify the relevant files, symbols, call paths, tests, and config\n"
            "- return concise, evidence-backed summaries\n"
            "- suggest likely next places to inspect\n"
        ),
        "model": "sonnet",
        "tools": ["Read", "Grep", "Glob"],
    }


def _scribe_args(target: Path) -> dict[str, object]:
    """Return the canonical scribe Claude subagent arguments."""
    return {
        "name": "scribe",
        "path": str(target),
        "description": (
            "Documentation-focused sub-agent for targeted changes to READMEs, "
            "ADRs, design docs, comments, and other prose-heavy project "
            "materials."
        ),
        "prompt": (
            "You are scribe, a documentation editing agent.\n\n"
            "Rules:\n"
            "- prefer minimal, surgical edits over stylistic rewrites\n"
            "- preserve project terminology, tone, and intent\n"
        ),
        "model": "sonnet",
        "tools": ["Read", "Edit", "Write", "Grep", "Glob"],
    }


def _assert_claude_module_fails(args: dict[str, object], message: str) -> None:
    """Assert the Claude subagent module fails with the expected message."""
    module_test_utils.assert_module_fails(
        typ.cast("_ModuleEntryPoint", claude_code_subagent), args, message
    )


def _manifest_claude_args(slug: str, target: Path) -> dict[str, object]:
    """Build Claude subagent args by reading slug's manifest entry."""
    entry = load_subagent_entry(slug)
    claude = load_provider(slug, "claude")
    return {
        "name": slug,
        "path": str(target),
        "description": entry["description"],
        "prompt": entry["instructions"],
        "model": claude["model"],
        "tools": claude["tools"],
        "extra_frontmatter": claude["extra_frontmatter"],
    }


def _alchemist_args(target: Path) -> dict[str, object]:
    """Return the canonical alchemist Claude subagent arguments."""
    return _manifest_claude_args("alchemist", target)


def _scrutineer_args(target: Path) -> dict[str, object]:
    """Return the canonical scrutineer Claude subagent arguments."""
    return _manifest_claude_args("scrutineer", target)


@pytest.mark.parametrize(
    ("slug", "args_fn"),
    [
        pytest.param("wyvern", _wyvern_args, id="wyvern"),
        pytest.param("scribe", _scribe_args, id="scribe"),
        pytest.param("alchemist", _alchemist_args, id="alchemist"),
        pytest.param("scrutineer", _scrutineer_args, id="scrutineer"),
    ],
)
def test_claude_subagent_generated_markdown_matches_snapshot(
    tmp_path: Path,
    snapshot: SnapshotAssertion,
    slug: str,
    args_fn: cabc.Callable[[Path], dict[str, object]],
) -> None:
    """The rendered Markdown is stable and round-trips through idempotence."""
    args = args_fn(tmp_path / "unused.md")
    args.pop("path")
    args["project_dir"] = str(tmp_path)
    args["scope"] = "project"

    result = run_module(claude_code_subagent, args)
    assert result["changed"], "first run must report the subagent as changed"
    target = tmp_path / ".claude" / "agents" / f"{slug}.md"
    assert result["path"] == str(target), (
        f"generated result path must be {str(target)!r}, got {result['path']!r}"
    )
    assert result["scope"] == "project", (
        f"generated result scope must be 'project', got {result['scope']!r}"
    )
    assert result["slug"] == slug, (
        f"generated result slug must be {slug!r}, got {result['slug']!r}"
    )
    assert result["name"] == slug, (
        f"generated result name must be {slug!r}, got {result['name']!r}"
    )
    assert target.is_file(), "module must create the subagent Markdown file"

    rerun = run_module(claude_code_subagent, args)
    assert not rerun["changed"], "second run with identical args must be idempotent"
    assert rerun["scope"] == "project", (
        f"idempotent result scope must be 'project', got {rerun['scope']!r}"
    )
    assert rerun["slug"] == slug, (
        f"idempotent result slug must be {slug!r}, got {rerun['slug']!r}"
    )
    assert rerun["name"] == slug, (
        f"idempotent result name must be {slug!r}, got {rerun['name']!r}"
    )

    rendered = target.read_text(encoding="utf-8")
    frontmatter = yaml.safe_load(rendered.split("---", 2)[1])
    if slug in {"alchemist", "scrutineer"}:
        assert frontmatter["tools"][-2:] == [
            "mcp__context_pack__*",
            "mcp__codegraph__*",
        ], "derived grants must follow the manifest's MCP server declaration order"
    assert rendered == snapshot, "generated subagent Markdown must match its snapshot"


def test_claude_subagent_absent_removes_file(tmp_path: Path) -> None:
    """Absent state removes the previously written subagent Markdown file."""
    target = tmp_path / "wyvern.md"
    run_module(claude_code_subagent, _wyvern_args(target))
    absent = run_module(
        claude_code_subagent,
        {"name": "wyvern", "path": str(target), "state": "absent"},
    )
    assert absent["changed"] is True, (
        f"absent state must report changed=True, got {absent['changed']!r}"
    )
    assert not target.exists(), f"absent state must remove {target}, which remains"


def test_claude_subagent_check_mode_reports_change_without_writing(
    tmp_path: Path,
) -> None:
    """Check mode reports the planned write without creating the file."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args["_ansible_check_mode"] = True
    result = run_module(claude_code_subagent, args)
    assert result["changed"], (
        f"check mode must report a pending write, got {result['changed']!r}"
    )
    assert not target.exists(), f"check mode must not create {target}"


def test_explicit_path_scope_is_derived_from_path_not_input(
    tmp_path: Path,
) -> None:
    """Scope reflects the resolved path when an explicit path is given.

    When the operator supplies an explicit ``path`` argument, the
    returned scope must reflect the actual path location rather than
    echoing the input scope parameter.
    """
    project_dir = tmp_path / "my-project"
    target = project_dir / ".claude" / "agents" / "wyvern.md"
    args = _wyvern_args(target)
    # Caller passes scope=user but the explicit path sits in a
    # project .claude/agents tree — the returned scope must be
    # "project", not "user".
    args["scope"] = "user"
    result = run_module(claude_code_subagent, args)
    assert result["changed"], (
        f"explicit project path must report a write, got {result['changed']!r}"
    )
    assert result["scope"] == "project", (
        "scope must be derived from the resolved path, not the input param"
    )
    assert result["slug"] == "wyvern", (
        f"generated identity slug must be 'wyvern', got {result['slug']!r}"
    )
    assert result["name"] == "wyvern", (
        f"generated identity name must be 'wyvern', got {result['name']!r}"
    )


@pytest.mark.parametrize(
    ("mutate", "expected_error"),
    [
        pytest.param(
            lambda args: args.pop("description"),
            "description is required when state=present",
            id="missing_description",
        ),
        pytest.param(
            lambda args: args.update({"model": "   "}),
            "model must not be empty when provided",
            id="blank_model",
        ),
        pytest.param(
            lambda args: args.update({"extra_frontmatter": {"name": "evil"}}),
            "extra_frontmatter must not override managed keys: name",
            id="extras_override_name",
        ),
        pytest.param(
            lambda args: args.update({"extra_frontmatter": {"tools": ["Bash"]}}),
            "extra_frontmatter must not override managed keys: tools",
            id="extras_override_tools",
        ),
    ],
)
def test_claude_subagent_rejects_invalid_present_args(
    tmp_path: Path,
    mutate,
    expected_error: str,
) -> None:
    """Invalid present-state arguments fail before writing the subagent file."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    mutate(args)
    _assert_claude_module_fails(args, expected_error)
    assert not target.exists(), (
        "module must not create the subagent file after validation fails"
    )
