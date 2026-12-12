"""Unit tests for the shared subagents module utilities.

These tests exercise the provider-agnostic helpers (pure validators,
``resolved_scope``, ``resolved_slug``) directly so the contract can be
verified without standing up an ``AnsibleModule`` or a provider-specific
module. The Claude- and Codex-side adapter tests live alongside their
respective modules.
"""

from __future__ import annotations

import dataclasses
import re

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    subagents as common,
)
from hypothesis import given
from hypothesis import strategies as st

_DEMO_PATTERN = re.compile(r"^[a-z]+(-[a-z]+)*$")
_DEMO_DESCRIPTION = "lowercase letters and hyphens only"


@pytest.mark.parametrize(
    ("params", "fields", "expected"),
    [
        pytest.param({"model": "sonnet"}, ("model",), [], id="non_blank_value"),
        pytest.param({"model": None}, ("model",), [], id="none_value"),
        pytest.param(
            {"model": "   "},
            ("model",),
            ["model must not be empty when provided"],
            id="whitespace_only_flagged",
        ),
        pytest.param(
            {"model": "", "effort": ""},
            ("model", "effort"),
            [
                "model must not be empty when provided",
                "effort must not be empty when provided",
            ],
            id="multiple_blank_values_all_reported",
        ),
        pytest.param({}, ("model",), [], id="missing_key_is_absent"),
    ],
)
def test_validate_optional_string_fields(params, fields, expected) -> None:
    """Blank strings are flagged; absence and non-blank values are accepted."""
    assert common.validate_optional_string_fields(params, fields) == expected, (
        "expected common.validate_optional_string_fields(params, fields) to equal expected"
    )


@pytest.mark.parametrize(
    ("extra", "managed", "expected"),
    [
        pytest.param(None, ("name",), [], id="none_treated_as_absent"),
        pytest.param({}, ("name",), [], id="empty_mapping_accepted"),
        pytest.param(
            {"color": "blue"},
            ("name",),
            [],
            id="non_overlapping_extras_accepted",
        ),
        pytest.param(
            {"name": "evil"},
            ("name", "description"),
            ["extra_frontmatter must not override managed keys: name"],
            id="single_managed_overlap",
        ),
        pytest.param(
            {"name": "x", "description": "y"},
            ("name", "description"),
            ["extra_frontmatter must not override managed keys: description, name"],
            id="multiple_managed_overlap_sorted",
        ),
        pytest.param(
            [],
            ("name",),
            ["extra_frontmatter must be a mapping"],
            id="empty_list_type_error",
        ),
        pytest.param(
            "color: blue",
            ("name",),
            ["extra_frontmatter must be a mapping"],
            id="non_empty_string_type_error",
        ),
        pytest.param(
            0, ("name",), ["extra_frontmatter must be a mapping"], id="zero_type_error"
        ),
    ],
)
def test_validate_extra_frontmatter_against_managed_keys(
    extra, managed, expected
) -> None:
    """The helper distinguishes absence, overrides, and shape errors."""
    assert (
        common.validate_extra_frontmatter_against_managed_keys(extra, managed)
        == expected
    ), (
        "expected common.validate_extra_frontmatter_against_managed_keys(extra, managed) to equal expected"
    )


@pytest.mark.parametrize(
    ("params", "fields", "expected_count"),
    [
        pytest.param({"name": "wyvern"}, ("name", "slug"), 0, id="well_formed_name"),
        pytest.param({"slug": None}, ("name", "slug"), 0, id="none_value_skipped"),
        pytest.param(
            {"name": "Wyvern_Recon"},
            ("name", "slug"),
            1,
            id="uppercase_and_underscore_rejected",
        ),
        pytest.param(
            {"name": "ok", "slug": "BAD"},
            ("name", "slug"),
            1,
            id="only_failing_field_reported",
        ),
        pytest.param(
            {"name": 42},
            ("name",),
            1,
            id="non_string_rejected",
        ),
    ],
)
def test_validate_identifier_fields(params, fields, expected_count) -> None:
    """The validator reports breaches per field without raising on absence."""
    errors = common.validate_identifier_fields(
        params, _DEMO_PATTERN, _DEMO_DESCRIPTION, fields
    )
    assert len(errors) == expected_count, "expected len(errors) to equal expected_count"
    for error in errors:
        assert _DEMO_DESCRIPTION in error, "expected error to contain _DEMO_DESCRIPTION"


@dataclasses.dataclass(frozen=True, slots=True)
class _ResolvedScopeCase:
    """One test scenario for resolved_scope (no environment mutation required)."""

    description: str
    path: str
    explicit_path: str | None
    input_scope: str
    user_dir: str
    project_segments: tuple[str, str]
    expected: str


_RESOLVED_SCOPE_CASES = [
    _ResolvedScopeCase(
        description="echoes_input_when_no_explicit_path",
        path="/home/op/.claude/agents/wyvern.md",
        explicit_path=None,
        input_scope="user",
        user_dir="~/.claude/agents",
        project_segments=(".claude", "agents"),
        expected="user",
    ),
    _ResolvedScopeCase(
        description="derives_project_scope_from_explicit_path",
        path="/srv/my-repo/.claude/agents/wyvern.md",
        explicit_path="/srv/my-repo/.claude/agents/wyvern.md",
        input_scope="user",
        user_dir="~/.claude/agents",
        project_segments=(".claude", "agents"),
        expected="project",
    ),
    _ResolvedScopeCase(
        description="falls_back_to_input_scope_for_ambiguous_paths",
        path="wyvern.md",
        explicit_path="wyvern.md",
        input_scope="user",
        user_dir="~/.claude/agents",
        project_segments=(".claude", "agents"),
        expected="user",
    ),
    _ResolvedScopeCase(
        description="supports_alternative_provider_segments",
        path="/srv/my-repo/.codex/agents/reviewer.toml",
        explicit_path="/srv/my-repo/.codex/agents/reviewer.toml",
        input_scope="user",
        user_dir="~/.codex/agents",
        project_segments=(".codex", "agents"),
        expected="project",
    ),
]


@pytest.mark.parametrize("case", _RESOLVED_SCOPE_CASES, ids=lambda c: c.description)
def test_resolved_scope_cases(case: _ResolvedScopeCase) -> None:
    """resolved_scope returns the expected scope for each documented scenario."""
    assert (
        common.resolved_scope(
            case.path,
            explicit_path=case.explicit_path,
            input_scope=case.input_scope,
            scope_config=common.ScopeConfig(
                user_dir=case.user_dir,
                project_segments=case.project_segments,
            ),
        )
        == case.expected
    ), "test_resolved_scope_cases: the contract assertion must hold"


def test_resolved_scope_derives_user_scope_from_home_dir(monkeypatch) -> None:
    """An explicit path under the resolved user directory yields user scope."""
    monkeypatch.setenv("HOME", "/home/op")
    assert (
        common.resolved_scope(
            "/home/op/.claude/agents/wyvern.md",
            explicit_path="/home/op/.claude/agents/wyvern.md",
            input_scope="project",
            scope_config=common.ScopeConfig(
                user_dir="~/.claude/agents",
                project_segments=(".claude", "agents"),
            ),
        )
        == "user"
    ), (
        "test_resolved_scope_derives_user_scope_from_home_dir: the contract assertion must hold"
    )


@given(
    path=st.text(min_size=1, max_size=120),
    input_scope=st.sampled_from(["user", "project"]),
)
def test_resolved_scope_always_echoes_input_when_no_explicit_path(
    path: str,
    input_scope: str,
) -> None:
    """Return input_scope unchanged when explicit_path is None.

    The result is independent of the path contents.
    """
    result = common.resolved_scope(
        path,
        explicit_path=None,
        input_scope=input_scope,
        scope_config=common.ScopeConfig(
            user_dir="~/.claude/agents",
            project_segments=(".claude", "agents"),
        ),
    )
    assert result == input_scope, (
        f"resolved_scope must echo {input_scope!r} when no explicit_path "
        f"is given; got {result!r} for path {path!r}"
    )


def _identity_slugify(value: str) -> str:
    """Return the input unchanged so tests can isolate the path-stem path."""
    return value


def test_resolved_slug_prefers_path_stem() -> None:
    """The slug always matches the on-disk file stem when present."""
    assert (
        common.resolved_slug(
            "/home/test-agent/wyvern.md", "ignored", "name", _identity_slugify
        )
        == "wyvern"
    ), "test_resolved_slug_prefers_path_stem: the contract assertion must hold"


def test_resolved_slug_falls_back_to_explicit_slug_when_path_lacks_stem() -> None:
    """An empty path stem falls back to the operator-supplied slug."""
    assert (
        common.resolved_slug("", "reconnaissance", "name", _identity_slugify)
        == "reconnaissance"
    ), (
        "expected common.resolved_slug('', 'reconnaissance', 'name', _identity_slugify) to equal 'reconnaissance'"
    )


def test_resolved_slug_falls_back_to_slugified_name_when_slug_missing() -> None:
    """An empty path and slug delegates to ``slugify(name)``."""
    assert common.resolved_slug("", None, "wyvern", _identity_slugify) == "wyvern", (
        "expected common.resolved_slug('', None, 'wyvern', _identity_slugify) to equal 'wyvern'"
    )
