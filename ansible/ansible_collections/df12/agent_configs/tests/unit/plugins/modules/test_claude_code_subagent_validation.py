"""Validation unit tests for the claude_code_subagent module.

Cover ``state=present`` required fields, blank-value rejection, the
Claude Code identifier shape, managed-key protection in
``extra_frontmatter``, and the absent-state identifier guard. Pure
helper contracts are exercised in
``test_claude_code_subagent_contracts.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_subagent,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.conftest import (
    _wyvern_args,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)


def test_present_requires_description(tmp_path: Path) -> None:
    """state=present without description fails with the documented message."""
    target = tmp_path / "wyvern.md"
    assert_module_fails(
        claude_code_subagent,
        {"name": "wyvern", "path": str(target), "model": "sonnet"},
        "description is required when state=present",
    )
    assert not target.exists(), "module must not create a file when validation fails"


def test_present_rejects_whitespace_only_description(tmp_path: Path) -> None:
    """state=present with a whitespace-only description fails fast."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args["description"] = "   "
    assert_module_fails(
        claude_code_subagent,
        args,
        "description is required when state=present",
    )
    assert not target.exists(), "expected target not to exist"


@pytest.mark.parametrize(
    "field",
    ["name", "slug"],
)
@pytest.mark.parametrize(
    "value",
    ["Wyvern", "wyvern_recon", "wyvern!", "code_reviewer", "1wyvern", "-wyvern"],
)
def test_identifier_fields_must_match_claude_pattern(
    tmp_path: Path, field: str, value: str
) -> None:
    """Identifiers must use lowercase letters and hyphens per Claude Code docs."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args[field] = value
    assert_module_fails(
        claude_code_subagent,
        args,
        f"{field} must use lowercase letters and hyphens only",
    )
    assert not target.exists(), "expected target not to exist"


def test_blank_model_is_rejected(tmp_path: Path) -> None:
    """All-whitespace model identifiers are rejected before any write."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args["model"] = "   "
    assert_module_fails(
        claude_code_subagent, args, "model must not be empty when provided"
    )
    assert not target.exists(), "expected target not to exist"


@pytest.mark.parametrize(
    "key",
    ["name", "description", "model", "tools"],
)
def test_extra_frontmatter_cannot_override_managed_keys(
    tmp_path: Path, key: str
) -> None:
    """extra_frontmatter must not silently replace managed fields."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args["extra_frontmatter"] = {key: "hostile"}
    assert_module_fails(
        claude_code_subagent,
        args,
        f"extra_frontmatter must not override managed keys: {key}",
    )


def test_extra_frontmatter_preserves_non_managed_keys(tmp_path: Path) -> None:
    """Non-managed extra_frontmatter keys land in the rendered front matter."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args["extra_frontmatter"] = {"color": "blue"}
    run_module(claude_code_subagent, args)
    rendered = target.read_text(encoding="utf-8")
    assert 'color: "blue"' in rendered, (
        "extra_frontmatter must preserve operator-supplied non-managed keys"
    )


@pytest.mark.parametrize(
    "non_mapping_value",
    [
        pytest.param([], id="empty_list"),
        pytest.param([("color", "blue")], id="non_empty_list"),
        pytest.param(0, id="zero"),
        pytest.param("", id="empty_string"),
        pytest.param("color: blue", id="non_empty_string"),
    ],
)
def test_validator_rejects_non_mapping_extra_frontmatter(
    non_mapping_value: object,
) -> None:
    """Falsey non-mapping values must surface the type error, not be coerced."""
    errors = claude_code_subagent.validate_subagent_params({
        "state": "present",
        "name": "wyvern",
        "description": "x",
        "extra_frontmatter": non_mapping_value,
    })
    assert "extra_frontmatter must be a mapping" in errors, (
        f"validator must reject the non-mapping value {non_mapping_value!r} "
        "rather than silently coerce it to an empty dict"
    )


def test_validator_treats_missing_extra_frontmatter_as_absent() -> None:
    """An absent extra_frontmatter key must not fire the type error."""
    errors = claude_code_subagent.validate_subagent_params({
        "state": "present",
        "name": "wyvern",
        "description": "x",
    })
    assert all("extra_frontmatter" not in error for error in errors), (
        "validator must accept the absence of extra_frontmatter as a valid "
        "shape, distinct from a falsey non-mapping value"
    )


@pytest.mark.parametrize(
    ("servers", "message"),
    [
        pytest.param(
            "context_pack",
            "extra_frontmatter.mcpServers must be a list",
            id="not-a-list",
        ),
        pytest.param(
            [1],
            "extra_frontmatter.mcpServers[0] must be a string or mapping",
            id="invalid-entry",
        ),
        pytest.param(
            [""],
            "extra_frontmatter.mcpServers[0] must not be empty",
            id="empty-name",
        ),
        pytest.param(
            [" context_pack"],
            "extra_frontmatter.mcpServers[0] must not have surrounding whitespace",
            id="leading-whitespace-in-name",
        ),
        pytest.param(
            ["context_pack "],
            "extra_frontmatter.mcpServers[0] must not have surrounding whitespace",
            id="trailing-whitespace-in-name",
        ),
        pytest.param(
            [{"": {}}],
            "extra_frontmatter.mcpServers[0] server names must not be empty",
            id="empty-inline-mapping-name",
        ),
        pytest.param(
            [{" context_pack": {}}],
            "extra_frontmatter.mcpServers[0] server names must not have surrounding whitespace",
            id="leading-whitespace-in-inline-mapping-name",
        ),
        pytest.param(
            [{"context_pack ": {}}],
            "extra_frontmatter.mcpServers[0] server names must not have surrounding whitespace",
            id="trailing-whitespace-in-inline-mapping-name",
        ),
        pytest.param(
            [{}],
            "extra_frontmatter.mcpServers[0] must contain at least one server name",
            id="empty-mapping",
        ),
    ],
)
def test_explicit_tools_validate_mcp_server_declarations(
    tmp_path: Path, servers: object, message: str
) -> None:
    """Explicit allowlists require MCP declarations to have supported shapes."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args["extra_frontmatter"] = {"mcpServers": servers}

    assert_module_fails(claude_code_subagent, args, message)
    assert not target.exists(), "invalid MCP declarations must fail before writing"


def test_inline_mcp_server_mapping_requires_string_keys() -> None:
    """Pure validation rejects mapping keys that module transport cannot encode."""
    errors = claude_code_subagent.validate_subagent_params({
        "state": "present",
        "name": "wyvern",
        "description": "Fast reconnaissance.",
        "tools": [],
        "extra_frontmatter": {"mcpServers": [{1: {}}]},
    })

    assert "extra_frontmatter.mcpServers[0] keys must be strings" in errors, (
        "inline MCP server definitions must reject non-string names"
    )


def test_inline_mcp_server_mapping_accumulates_key_errors_in_order() -> None:
    """Invalid mapping keys are reported without skipping later entries."""
    errors = claude_code_subagent.validate_subagent_params({
        "state": "present",
        "name": "wyvern",
        "description": "Fast reconnaissance.",
        "tools": [],
        "extra_frontmatter": {
            "mcpServers": [{"codegraph": {}, 1: {}, "": {}, " padded ": {}}]
        },
    })

    assert errors == [
        "extra_frontmatter.mcpServers[0] keys must be strings",
        "extra_frontmatter.mcpServers[0] server names must not be empty",
        "extra_frontmatter.mcpServers[0] server names must not have surrounding whitespace",
    ], "all invalid mapping keys must be reported in declaration order"


def test_malformed_mcp_servers_are_not_validated_when_tools_are_omitted(
    tmp_path: Path,
) -> None:
    """Inherited tools leave MCP server front matter outside grant derivation."""
    target = tmp_path / "wyvern.md"
    args = _wyvern_args(target)
    args.pop("tools")
    args["extra_frontmatter"] = {"mcpServers": "context_pack"}

    result = run_module(claude_code_subagent, args)

    assert result["changed"] is True, (
        "malformed MCP front matter is allowed when tools are omitted"
    )
    assert target.is_file(), "omitting tools must still render the subagent file"


def test_absent_state_rejects_non_conforming_identifiers(tmp_path: Path) -> None:
    """state=absent must still validate identifiers before touching files."""
    target = tmp_path / "ignored.md"
    assert_module_fails(
        claude_code_subagent,
        {
            "name": "Wyvern_Recon",
            "path": str(target),
            "state": "absent",
        },
        "name must use lowercase letters and hyphens only",
    )
    # The fail-fast on identifier validation must happen before the file
    # operation runs, so an unrelated file at the target path must remain
    # untouched.
    target.write_text("untouched")
    assert_module_fails(
        claude_code_subagent,
        {
            "name": "Wyvern_Recon",
            "path": str(target),
            "state": "absent",
        },
        "name must use lowercase letters and hyphens only",
    )
    assert target.read_text() == "untouched", (
        "module must reject the identifier before invoking the file removal"
    )
