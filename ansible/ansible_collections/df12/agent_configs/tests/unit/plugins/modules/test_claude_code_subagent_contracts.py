"""Contract tests for the claude_code_subagent module.

The pure helpers exercised here (``build_frontmatter``, ``resolve_path``)
live in ``module_utils.claude_subagent_config`` and are re-exported by the
module file; each is callable without an ``AnsibleModule`` instance, so
these tests pin the side-effect-free contract directly. The scope-reporting
cases run the module end to end and assert on the ``scope`` it returns,
which is the operator-visible behaviour the Claude scope bindings exist to
produce.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_subagent,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.conftest import (
    _wyvern_args,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)


def test_build_frontmatter_pure_returns_value_and_errors() -> None:
    """`build_frontmatter` is callable without an AnsibleModule."""
    params = {
        "state": "present",
        "name": "wyvern",
        "description": "Fast reconnaissance.",
        "model": "sonnet",
        "tools": ["Read", "Grep", "Glob"],
        "extra_frontmatter": {"color": "blue"},
    }
    frontmatter, errors = claude_code_subagent.build_frontmatter(params)
    assert errors == [], "expected errors to match expected output"
    assert frontmatter["name"] == "wyvern", (
        "expected frontmatter['name'] to equal 'wyvern'"
    )
    assert frontmatter["color"] == "blue", (
        "expected frontmatter['color'] to equal 'blue'"
    )


def test_build_frontmatter_pure_surfaces_validation_errors() -> None:
    """`build_frontmatter` returns the validator errors instead of raising."""
    params = {"state": "present", "name": "wyvern"}
    frontmatter, errors = claude_code_subagent.build_frontmatter(params)
    assert frontmatter == {}, "expected frontmatter to match expected output"
    assert errors == ["description is required when state=present"], (
        "expected errors to match expected output"
    )


@pytest.mark.parametrize(
    ("servers", "tools", "expected_tools"),
    [
        pytest.param(
            ["context_pack", "firecrawl"],
            ["Read", "Grep"],
            ["Read", "Grep", "mcp__context_pack__*", "mcp__firecrawl__*"],
            id="ordered-string-servers",
        ),
        pytest.param(
            ["context_pack", {"codegraph": {"command": "codegraph-mcp"}}],
            ["Read"],
            ["Read", "mcp__context_pack__*", "mcp__codegraph__*"],
            id="mixed-string-and-inline-mapping-servers",
        ),
        pytest.param(
            [{"codegraph": {}, "firecrawl": {}}],
            ["Read"],
            ["Read", "mcp__codegraph__*", "mcp__firecrawl__*"],
            id="inline-mapping-key-order",
        ),
        pytest.param(
            ["context_pack", "firecrawl"],
            ["Read", "mcp__context_pack__*"],
            ["Read", "mcp__context_pack__*", "mcp__firecrawl__*"],
            id="existing-wildcard-keeps-its-position",
        ),
        pytest.param(
            ["context_pack"],
            ["Read", "mcp__context_pack__read"],
            ["Read", "mcp__context_pack__read", "mcp__context_pack__*"],
            id="narrow-tool-does-not-cover-wildcard",
        ),
        pytest.param(
            ["context_pack", "context_pack"],
            ["Read"],
            ["Read", "mcp__context_pack__*"],
            id="duplicate-server-adds-one-grant",
        ),
    ],
)
def test_build_frontmatter_derives_mcp_server_tool_grants(
    servers: list[object], tools: list[str], expected_tools: list[str]
) -> None:
    """Explicit tool allowlists gain ordered MCP server wildcards."""
    params: dict[str, object] = {
        "state": "present",
        "name": "wyvern",
        "description": "Fast reconnaissance.",
        "tools": tools,
        "extra_frontmatter": {"mcpServers": servers},
    }
    original_params = copy.deepcopy(params)

    frontmatter, errors = claude_code_subagent.build_frontmatter(params)

    assert errors == [], f"valid MCP declarations returned errors: {errors!r}"
    assert frontmatter["tools"] == expected_tools, (
        "derived grants must follow supplied tools in server declaration order"
    )
    assert params == original_params, "front matter building must not mutate inputs"


def test_build_frontmatter_omits_tools_when_not_supplied() -> None:
    """Omitted tools inherit the parent and do not trigger derived grants."""
    params = {
        "state": "present",
        "name": "wyvern",
        "description": "Fast reconnaissance.",
        "extra_frontmatter": {"mcpServers": ["context_pack"]},
    }

    frontmatter, errors = claude_code_subagent.build_frontmatter(params)

    assert errors == [], f"omitted tools must not validate MCP declarations: {errors!r}"
    assert "tools" not in frontmatter, "omitted tools must remain absent"


def test_build_frontmatter_derives_grants_for_an_empty_tool_allowlist() -> None:
    """An explicit empty allowlist receives only grants for declared servers."""
    frontmatter, errors = claude_code_subagent.build_frontmatter({
        "state": "present",
        "name": "wyvern",
        "description": "Fast reconnaissance.",
        "tools": [],
        "extra_frontmatter": {"mcpServers": ["context_pack"]},
    })

    assert errors == [], f"an empty allowlist must accept valid MCP servers: {errors!r}"
    assert frontmatter["tools"] == ["mcp__context_pack__*"], (
        "an explicit empty allowlist must receive only derived server grants"
    )


def test_build_frontmatter_leaves_tools_unchanged_without_mcp_servers() -> None:
    """A tool allowlist without MCP declarations stays exactly as supplied."""
    tools = ["Read", "Grep"]
    frontmatter, errors = claude_code_subagent.build_frontmatter({
        "state": "present",
        "name": "wyvern",
        "description": "Fast reconnaissance.",
        "tools": tools,
    })

    assert errors == [], f"tools without MCP declarations must be valid: {errors!r}"
    assert frontmatter["tools"] == tools, (
        "tools must stay unchanged without MCP servers"
    )


def test_resolve_path_pure_returns_path_and_no_error(tmp_path: Path) -> None:
    """`resolve_path` returns the resolved path when the inputs are well formed."""
    explicit = tmp_path / "wyvern.md"
    params = {"path": str(explicit), "name": "wyvern", "scope": "user"}
    path, error = claude_code_subagent.resolve_path(params)
    assert path == str(explicit), "expected path to equal str(explicit)"
    assert error is None, "expected error to be None"


def test_resolve_path_pure_surfaces_scope_error() -> None:
    """`resolve_path` returns a message when scope=project lacks project_dir."""
    params = {"name": "wyvern", "scope": "project"}
    path, error = claude_code_subagent.resolve_path(params)
    assert path is None, "expected path to be None"
    assert error is not None, "expected error not to be None"
    assert "project_dir" in error, "expected error to contain 'project_dir'"


def test_reported_scope_echoes_input_scope_when_no_explicit_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without an explicit path the module reports the operator's scope."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    user_args = _wyvern_args(tmp_path / "unused.md")
    user_args.pop("path")
    user_args["scope"] = "user"
    assert run_module(claude_code_subagent, user_args)["scope"] == "user", (
        "the module must defer to the operator-selected policy when no "
        "explicit path was supplied"
    )

    project_dir = tmp_path / "repo"
    project_dir.mkdir()
    project_args = _wyvern_args(tmp_path / "unused.md")
    project_args.pop("path")
    project_args["scope"] = "project"
    project_args["project_dir"] = str(project_dir)
    assert run_module(claude_code_subagent, project_args)["scope"] == "project", (
        "the module must echo project-scope intent verbatim when no explicit "
        "path was supplied"
    )


def test_reported_scope_derives_project_scope_from_explicit_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit absolute path containing .claude/agents reports project scope."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    target = tmp_path / "repo" / ".claude" / "agents" / "wyvern.md"
    args = _wyvern_args(target)
    args["scope"] = "user"
    assert run_module(claude_code_subagent, args)["scope"] == "project", (
        "the module must derive project scope from an absolute path that "
        "traverses a .claude/agents segment outwith the user home"
    )


def test_reported_scope_derives_user_scope_from_explicit_user_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An explicit path under ~/.claude/agents reports user scope.

    This locks in the user-home precedence rule: even when the operator
    requests ``scope=project``, an explicit path that expands to sit inside
    ``~/.claude/agents`` must yield ``user`` because the path's location is
    authoritative over the requested scope.
    """
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    args = _wyvern_args(home / ".claude" / "agents" / "wyvern.md")
    args["scope"] = "project"
    assert run_module(claude_code_subagent, args)["scope"] == "user", (
        "the module must derive user scope from an explicit path that expands "
        "to sit under ~/.claude/agents, overriding the requested scope"
    )
