"""Unit tests for the codex_subagent_helpers module utilities.

The orchestrator helpers (``handle_present``/``handle_absent``) are
exercised through the existing module-level tests in
``test_codex_cli_subagent_unit.py``; these unit tests focus on the pure
helpers that are now callable without an ``AnsibleModule`` instance.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    codex_ops as helpers,
)

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule

_OMITTED = object()
# The helper must render an absolute home path: Codex passes env values to
# the MCP server verbatim, so a literal "~" would create a "./~" directory
# in the agent's session cwd.
_EXPANDED_CONTEXT_PACK_ROOT = str(Path("~/.local/state/context-pack").expanduser())


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        pytest.param(
            {
                "description": "Review changes.",
                "developer_instructions": "Inspect the diff.",
                "model": "gpt-5",
            },
            [],
            id="valid_minimal_params",
        ),
        pytest.param(
            {"developer_instructions": "x"},
            ["description is required when state=present"],
            id="missing_description",
        ),
        pytest.param(
            {"description": "x"},
            ["developer_instructions is required when state=present"],
            id="missing_developer_instructions",
        ),
        pytest.param(
            {"description": "x", "developer_instructions": "y", "model": "   "},
            ["model must not be empty when provided"],
            id="blank_model",
        ),
        pytest.param(
            {
                "description": "x",
                "developer_instructions": "y",
                "sandbox_mode": "  ",
            },
            ["sandbox_mode must not be empty when provided"],
            id="blank_sandbox_mode",
        ),
    ],
)
def test_validate_subagent_definition_params(params, expected) -> None:
    """The validator reports a deterministic single first failure cause."""
    assert helpers.validate_subagent_definition_params(params) == expected, (
        "expected helpers.validate_subagent_definition_params(params) to equal expected"
    )


def test_build_subagent_definition_drops_none_keys() -> None:
    """Optional keys whose value is ``None`` are dropped from the TOML map."""
    result = helpers.build_subagent_definition({
        "name": "Reviewer",
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
    })
    assert result == {
        "name": "Reviewer",
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
    }, "expected result to match expected output"


def test_build_subagent_definition_preserves_extra_keys() -> None:
    """Operator-supplied extras land in the rendered TOML map."""
    result = helpers.build_subagent_definition({
        "name": "Reviewer",
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
        "extra": {"custom_key": "value"},
    })
    assert result["custom_key"] == "value", (
        "expected result['custom_key'] to equal 'value'"
    )


@pytest.mark.parametrize(
    ("case_name", "mcp_servers", "expected_config", "expected_rendered"),
    [
        pytest.param("omitted", _OMITTED, None, _OMITTED, id="omitted_mcp_servers"),
        pytest.param("None", None, None, _OMITTED, id="none_mcp_servers"),
        pytest.param("empty", [], {}, {}, id="empty_mcp_servers"),
        pytest.param(
            "context_pack",
            ["context_pack"],
            {
                "context_pack": {
                    "command": "mcp-context-pack",
                    "env": {
                        "CONTEXT_PACK_ROOT": _EXPANDED_CONTEXT_PACK_ROOT,
                        "CONTEXT_PACK_SOURCE_ROOT": "__SESSION_CWD__",
                        "CONTEXT_PACK_LOG": "mcp_context_pack=info",
                        "CONTEXT_PACK_INITIALIZE_TIMEOUT_MS": "20000",
                        "CONTEXT_PACK_MAX_PACK_BYTES": "524288",
                        "CONTEXT_PACK_MAX_SOURCE_BYTES": "2097152",
                        "CONTEXT_PACK_EXPIRED_GRACE_SECONDS": "900",
                    },
                }
            },
            {
                "context_pack": {
                    "command": "mcp-context-pack",
                    "env": {
                        "CONTEXT_PACK_ROOT": _EXPANDED_CONTEXT_PACK_ROOT,
                        "CONTEXT_PACK_SOURCE_ROOT": "__SESSION_CWD__",
                        "CONTEXT_PACK_LOG": "mcp_context_pack=info",
                        "CONTEXT_PACK_INITIALIZE_TIMEOUT_MS": "20000",
                        "CONTEXT_PACK_MAX_PACK_BYTES": "524288",
                        "CONTEXT_PACK_MAX_SOURCE_BYTES": "2097152",
                        "CONTEXT_PACK_EXPIRED_GRACE_SECONDS": "900",
                    },
                }
            },
            id="context_pack_mcp_server",
        ),
    ],
)
def test_build_subagent_definition_renders_mcp_selection(
    case_name: str,
    mcp_servers: object,
    expected_config: dict[str, dict[str, object]] | None,
    expected_rendered: object,
) -> None:
    """MCP selections render as Codex config tables or stay omitted."""
    base_params = {
        "name": "Reviewer",
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
    }
    params: dict[str, object] = dict(base_params)
    helper_input: object = None
    if mcp_servers is not _OMITTED:
        params["mcp_servers"] = mcp_servers
        helper_input = mcp_servers

    assert helpers.build_mcp_server_config(helper_input) == expected_config, (
        f"expected {case_name} MCP selection to normalise to the configured "
        "server definition contract"
    )

    rendered = helpers.build_subagent_definition(params)
    if expected_rendered is _OMITTED:
        assert "mcp_servers" not in rendered, (
            f"expected {case_name} MCP selection to omit mcp_servers from "
            "the rendered subagent definition"
        )
    else:
        assert rendered["mcp_servers"] == expected_rendered, (
            f"expected {case_name} MCP selection to render the configured "
            "mcp_servers definition table"
        )

    if mcp_servers == []:
        assert rendered != helpers.build_subagent_definition(base_params), (
            "expected explicit empty MCP selection to remain distinct from "
            "an omitted MCP selection"
        )


def test_context_pack_root_renders_as_absolute_home_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CONTEXT_PACK_ROOT expands against HOME to an exact absolute path."""
    monkeypatch.setenv("HOME", "/home/example")
    config = helpers.build_mcp_server_config(["context_pack"])
    assert config is not None, "expected config not to be None"
    root = config["context_pack"]["env"]["CONTEXT_PACK_ROOT"]
    assert root == "/home/example/.local/state/context-pack", (
        "the leading '~' must expand against HOME to an absolute state path; "
        "a literal '~' passed verbatim to the MCP server would create a "
        "'./~' directory in the agent's session cwd"
    )


def test_build_subagent_definition_rejects_unsupported_mcp_selection() -> None:
    """Unsupported MCP selections fail before rendering invalid Codex TOML."""
    params = {
        "name": "Reviewer",
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
        "mcp_servers": ["repo-tools"],
    }

    with pytest.raises(
        helpers.UnsupportedMcpServerError,
        match=(
            "Unsupported Codex subagent MCP server 'repo-tools'; "
            "supported names: context_pack"
        ),
    ):
        helpers.build_subagent_definition(params)


def test_build_subagent_definition_extras_cannot_replace_managed_keys() -> None:
    """Managed keys take precedence over conflicting extras.

    The builder merges extras into the desired mapping using
    ``key not in desired`` so a hostile ``extra`` mapping cannot replace
    the canonical ``name`` or ``description`` values.
    """
    result = helpers.build_subagent_definition({
        "name": "Reviewer",
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
        "extra": {"name": "Hostile", "description": "Hostile"},
    })
    assert result["name"] == "Reviewer", "expected result['name'] to equal 'Reviewer'"
    assert result["description"] == "Review changes.", (
        "expected result['description'] to equal 'Review changes.'"
    )


def test_build_validated_subagent_definition_requires_present_fields() -> None:
    """The validated builder refuses present-state parameters with no description."""
    with pytest.raises(ValueError, match="description is required when state=present"):
        helpers.build_validated_subagent_definition({
            "name": "Reviewer",
            "developer_instructions": "Inspect the diff.",
        })


def test_build_validated_subagent_definition_reports_unsupported_mcp_server() -> None:
    """An unsupported MCP selection surfaces as ``ValueError``, not a module exit."""
    with pytest.raises(ValueError, match="Unsupported Codex subagent MCP server"):
        helpers.build_validated_subagent_definition({
            "name": "Reviewer",
            "description": "Review changes.",
            "developer_instructions": "Inspect the diff.",
            "mcp_servers": ["repo-tools"],
        })


def test_build_validated_subagent_definition_returns_rendered_toml() -> None:
    """A valid present-state mapping renders the same document as the raw builder."""
    params = {
        "name": "Reviewer",
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
    }
    validated = helpers.build_validated_subagent_definition(params)
    assert validated == helpers.build_subagent_definition(params), (
        "validation must not alter the rendered TOML document"
    )


def test_build_registry_definition_drops_unset_optionals() -> None:
    """Registry entries keep only description, config_file, and nicknames."""
    registry = helpers.build_registry_definition(
        {"description": "Review changes."}, "agents/reviewer.toml"
    )
    assert registry == {
        "description": "Review changes.",
        "config_file": "agents/reviewer.toml",
    }, f"unset optionals should be dropped from the entry, got {registry!r}"


def test_build_registry_definition_keeps_nickname_candidates() -> None:
    """Nickname candidates survive the ``clean_dict`` pass."""
    registry = helpers.build_registry_definition(
        {"nickname_candidates": ["reviewer", "review"]}, "agents/reviewer.toml"
    )
    assert registry["nickname_candidates"] == ["reviewer", "review"], (
        f"expected the candidates to survive, got {registry!r}"
    )


def test_resolve_subagent_path_prefers_an_explicit_path() -> None:
    """An explicit ``path`` bypasses scoped resolution entirely."""
    resolved = helpers.resolve_subagent_path({
        "path": "/srv/agents/reviewer.toml",
        "name": "Reviewer",
        "scope": "project",
    })
    assert resolved == "/srv/agents/reviewer.toml", (
        f"an explicit path should bypass scoped resolution, got {resolved!r}"
    )


def test_resolve_subagent_path_derives_the_slug_from_the_name() -> None:
    """Without an explicit slug the file stem comes from the subagent name."""
    resolved = helpers.resolve_subagent_path({"name": "Code Reviewer"})
    assert resolved.endswith("/.codex/agents/code-reviewer.toml"), (
        "expected the slugified name to name the TOML file"
    )


def test_resolve_subagent_path_requires_project_dir_for_project_scope() -> None:
    """A project-scoped subagent without ``project_dir`` raises ``ValueError``."""
    with pytest.raises(ValueError, match="project_dir is required"):
        helpers.resolve_subagent_path({"name": "Reviewer", "scope": "project"})


def test_resolve_config_path_honours_an_explicit_path() -> None:
    """An explicit ``config_path`` wins over every scoped default."""
    assert helpers.resolve_config_path({"config_path": "/srv/config.toml"}) == (
        "/srv/config.toml"
    ), "an explicit config_path should win over every scoped default"


def test_resolve_config_path_requires_project_dir_for_project_scope() -> None:
    """The config path follows the same project-scope rule as the subagent file."""
    with pytest.raises(ValueError, match="project_dir is required"):
        helpers.resolve_config_path({"scope": "project"})


def test_resolve_config_path_rejects_an_unknown_scope() -> None:
    """An unknown scope is refused rather than falling through to a default."""
    with pytest.raises(ValueError, match="Unsupported scope: global"):
        helpers.resolve_config_path({"scope": "global", "project_dir": "/srv/my-repo"})


def test_resolve_config_path_rejects_local_scope() -> None:
    """Codex has no local config scope, so this resource refuses one."""
    with pytest.raises(ValueError, match="does not support local scope"):
        helpers.resolve_config_path({"scope": "local", "project_dir": "/srv/my-repo"})


def test_error_message_prefers_message_attribute() -> None:
    """``error_message`` surfaces the ``.message`` attribute when present."""
    exc = helpers.RegistryWriteError("registry denied")
    assert helpers.error_message(exc) == "registry denied", (
        "expected helpers.error_message(exc) to equal 'registry denied'"
    )


def test_error_message_falls_back_to_str_for_plain_exceptions() -> None:
    """Plain exceptions surface via ``str(exc)`` so callers always see something."""
    exc = RuntimeError("boom")
    assert helpers.error_message(exc) == "boom", (
        "expected helpers.error_message(exc) to equal 'boom'"
    )


def test_registry_module_proxy_raises_registry_write_error_on_fail_json() -> None:
    """``RegistryModuleProxy.fail_json`` translates failures into a registry error."""

    class _DummyModule:
        """Stand in for a module outside check mode."""

        check_mode = False

    # _DummyModule duck-types the AnsibleModule surface RegistryModuleProxy
    # actually forwards to, so the cast records an honest substitution
    # rather than silencing a real type mismatch.
    proxy = helpers.RegistryModuleProxy(typ.cast("AnsibleModule", _DummyModule()))
    with pytest.raises(helpers.RegistryWriteError, match="registry denied"):
        proxy.fail_json(msg="registry denied")


def test_registry_module_proxy_delegates_other_attributes() -> None:
    """Attribute access falls through to the wrapped module unchanged."""

    class _DummyModule:
        """Stand in for a module in check mode."""

        check_mode = True

    # See test_registry_module_proxy_raises_registry_write_error_on_fail_json:
    # the dummy duck-types the delegated AnsibleModule surface.
    proxy = helpers.RegistryModuleProxy(typ.cast("AnsibleModule", _DummyModule()))
    assert proxy.check_mode is True, "expected proxy.check_mode to be True"
