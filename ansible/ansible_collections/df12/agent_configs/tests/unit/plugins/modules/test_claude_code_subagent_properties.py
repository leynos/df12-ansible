"""Hypothesis property tests for the claude_code_subagent module.

These tests drive the identifier validator, the slug normaliser, the
front-matter builder, and the rendered Markdown structure over the
full documented input space so the contract holds on inputs that
example-based tests cannot enumerate.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_markdown,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_subagent,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from hypothesis.strategies import characters, text

# Hypothesis property coverage: drive the identifier validator over the full
# space of lowercase letters and hyphens, plus a complementary deviating-shape
# space, to confirm the regex matches the Claude Code documented contract for
# every input we can synthesise.
_identifier_alphabet = st.text(
    alphabet=st.characters(
        whitelist_categories=(), whitelist_characters="abcdefghijklmnopqrstuvwxyz-"
    ),
    min_size=1,
    max_size=20,
)

_slug_input_alphabet = text(
    alphabet=characters(
        whitelist_categories=("Ll",),
        whitelist_characters="-",
    ),
    min_size=1,
    max_size=64,
)

_valid_slug = st.from_regex(claude_code_subagent._IDENTIFIER_PATTERN, fullmatch=True)

_safe_text_character = st.characters(blacklist_categories=("Cc", "Cs"))
_safe_non_space_character = st.characters(
    blacklist_categories=("Cc", "Cs", "Zl", "Zp", "Zs")
)


@st.composite
def _module_safe_text(draw: st.DrawFn, max_size: int) -> str:
    """Return non-blank text that Ansible can log during module setup."""
    first = draw(_safe_non_space_character)
    tail = draw(st.text(alphabet=_safe_text_character, max_size=max_size - 1))
    return f"{first}{tail}"


def _is_valid_slug_shape(value: str) -> bool:
    """Return True when a slug value has no leading, trailing, or consecutive hyphens."""
    return not value.startswith("-") and not value.endswith("-") and "--" not in value


@given(value=_identifier_alphabet)
def test_identifier_validator_accepts_well_formed_identifiers(value: str) -> None:
    """Any lowercase-letter-and-hyphen string in the allowed shape passes."""
    assume(_is_valid_slug_shape(value))
    errors = claude_code_subagent.validate_subagent_params({
        "state": "present",
        "name": value,
        "description": "x",
    })
    assert not any("name must use" in error for error in errors), (
        f"validator must accept {value!r} which matches the documented pattern"
    )


@given(
    value=st.text(
        alphabet=st.characters(blacklist_categories=("Cc", "Cs", "Zl", "Zp")),
        min_size=1,
        max_size=20,
    )
)
def test_identifier_validator_rejects_non_conforming_strings(value: str) -> None:
    """Strings that breach the lowercase-and-hyphen shape are rejected."""
    assume(not claude_code_subagent._IDENTIFIER_PATTERN.fullmatch(value))
    errors = claude_code_subagent.validate_subagent_params({
        "state": "present",
        "name": value,
        "description": "x",
    })
    assert any("name must use" in error for error in errors), (
        f"validator must reject {value!r} which breaches the documented pattern"
    )


@given(value=_slug_input_alphabet)
def test_slugify_of_valid_name_always_matches_identifier_pattern(
    value: str,
) -> None:
    """Slugify well-formed identifier input.

    Any generated valid name should produce a valid Claude Code identifier.
    """
    assume(_is_valid_slug_shape(value))
    result = config_markdown.slugify(value)
    assert claude_code_subagent._IDENTIFIER_PATTERN.fullmatch(result), (
        f"slugify({value!r}) = {result!r} does not match the identifier pattern"
    )


@settings(deadline=None)
@given(
    name=_valid_slug,
    description=_module_safe_text(max_size=80),
    model=st.one_of(st.none(), _valid_slug),
)
def test_build_frontmatter_managed_keys_are_always_in_canonical_order(
    name: str,
    description: str,
    model: str | None,
) -> None:
    """Build frontmatter with canonical managed-key ordering.

    The managed keys must stay in name, description, model, tools order
    regardless of input permutation.
    """
    params: dict[str, object] = {
        "state": "present",
        "name": name,
        "description": description,
        "model": model,
        "tools": None,
        "slug": None,
        "extra_frontmatter": {},
    }
    frontmatter, errors = claude_code_subagent.build_frontmatter(params)
    assume(not errors)
    expected_order = [
        k for k in ("name", "description", "model", "tools") if k in frontmatter
    ]
    actual_order = [
        k for k in frontmatter if k in claude_code_subagent.MANAGED_FRONTMATTER_KEYS
    ]
    assert actual_order == expected_order, (
        f"managed keys must appear in canonical order; got {actual_order!r}"
    )


@settings(deadline=None)
@given(
    tools=st.lists(st.text(max_size=30), max_size=12),
    servers=st.lists(
        st.text(min_size=1, max_size=20).filter(
            lambda name: bool(name.strip()) and name == name.strip()
        ),
        max_size=8,
    ),
)
def test_mcp_server_grant_derivation_preserves_order_and_is_idempotent(
    tools: list[str], servers: list[str]
) -> None:
    """Derived grants preserve caller entries and become a fixed point."""
    params: dict[str, object] = {
        "state": "present",
        "name": "wyvern",
        "description": "Fast reconnaissance.",
        "tools": tools,
        "extra_frontmatter": {"mcpServers": servers},
    }

    first_frontmatter, errors = claude_code_subagent.build_frontmatter(params)
    assert errors == [], f"valid generated MCP declarations returned errors: {errors!r}"
    derived_tools = first_frontmatter["tools"]
    assert derived_tools[: len(tools)] == tools, (
        "derivation must keep the supplied tool sequence at the front"
    )

    unique_servers = list(dict.fromkeys(servers))
    expected_appended = [
        f"mcp__{server}__*"
        for server in unique_servers
        if f"mcp__{server}__*" not in tools
    ]
    assert derived_tools[len(tools) :] == expected_appended, (
        "derived grants must be unique and follow server declaration order"
    )
    for server in unique_servers:
        wildcard = f"mcp__{server}__*"
        assert derived_tools.count(wildcard) == max(tools.count(wildcard), 1), (
            f"server {server!r} must have exactly one effective wildcard grant"
        )

    second_params = {**params, "tools": derived_tools}
    second_frontmatter, second_errors = claude_code_subagent.build_frontmatter(
        second_params
    )
    assert second_errors == [], (
        f"a second derivation returned errors: {second_errors!r}"
    )
    assert second_frontmatter["tools"] == derived_tools, (
        "deriving grants again must leave the tool list unchanged"
    )


# No deadline: each example does file work, so its time tracks machine load.
@settings(deadline=None)
@given(
    name=_valid_slug,
    description=_module_safe_text(max_size=80),
    model=st.one_of(st.none(), _valid_slug),
    prompt=_module_safe_text(max_size=200),
)
def test_generated_markdown_has_well_formed_structure(
    name: str,
    description: str,
    model: str | None,
    prompt: str,
) -> None:
    """The rendered subagent Markdown is structurally well formed.

    Drives the production rendering path (``run_module`` writing through
    ``manage_markdown_file``) over arbitrary valid managed fields and
    asserts only structural invariants: the file opens with a YAML
    front-matter delimiter, closes the front matter with a second
    delimiter, places the operator-supplied body after the second
    delimiter, and keeps the managed keys in canonical
    (``name``, ``description``, ``model``, ``tools``) order. The test
    deliberately makes no assertions about exact rendered text, so
    snapshot coverage in the dedicated snapshot suite remains the
    authoritative source of formatting truth.

    A per-example ``TemporaryDirectory`` replaces the function-scoped
    ``tmp_path`` fixture; Hypothesis's health check forbids pytest
    fixtures inside ``@given`` because they would not be reset between
    generated cases.
    """
    with tempfile.TemporaryDirectory() as raw_tmpdir:
        target = Path(raw_tmpdir) / "wyvern.md"
        args: dict[str, object] = {
            "name": name,
            "path": str(target),
            "description": description,
            "model": model,
            "prompt": prompt,
        }
        result = run_module(claude_code_subagent, args)
        assume(result.get("changed") is True)

        rendered = target.read_text(encoding="utf-8")
    assert rendered.startswith("---\n"), (
        "rendered Markdown must open with the YAML front-matter delimiter"
    )
    closing_index = rendered.find("\n---\n", len("---\n"))
    assert closing_index != -1, (
        "rendered Markdown must contain a closing front-matter delimiter"
    )
    body_start = closing_index + len("\n---\n")
    assert rendered[body_start:].strip(), (
        "rendered Markdown must place body text after the closing delimiter"
    )

    frontmatter_block = rendered[: closing_index + 1]
    managed_positions = [
        (key, frontmatter_block.find(f"{key}:"))
        for key in claude_code_subagent.MANAGED_FRONTMATTER_KEYS
    ]
    present_positions = [pos for _, pos in managed_positions if pos != -1]
    assert present_positions == sorted(present_positions), (
        "rendered managed keys must follow the canonical "
        "name/description/model/tools order, "
        f"got positions {managed_positions!r}"
    )
