"""Exercise Goose and DeepSeek domain helpers without an Ansible module."""

from __future__ import annotations

import importlib
import types
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common,
    config_paths,
    deepseek_tui_mcp_definition,
    file_mode,
    goose_extension_definition,
    goose_extension_types,
    goose_provider_definition,
)

_AGENT_MODULES = "ansible_collections.df12.agent_configs.plugins.modules"


def _module(dotted: str) -> types.ModuleType:
    """Import one collection module lazily."""
    return importlib.import_module(f"{_AGENT_MODULES}.{dotted}")


@pytest.mark.parametrize(
    ("name", "location_name", "slug"),
    [
        ("goose_hints", "HINTS_LOCATIONS", None),
        ("goose_secret", "SECRETS_LOCATIONS", None),
        ("goose_extension", "CONFIG_LOCATIONS", None),
        ("deepseek_tui_hook", "HOOK_LOCATIONS", None),
        ("deepseek_tui_mcp", "MCP_LOCATIONS", None),
        ("goose_plugin", "_plugin_locations", "demo"),
        ("goose_recipe", "_recipe_locations", "demo"),
    ],
)
def test_fixed_resource_locations_require_a_project_dir(
    name: str, location_name: str, slug: str | None
) -> None:
    """Shared path resolution rejects project scope without its root."""
    module = _module(name)
    location_factory = getattr(module, location_name)
    locations = location_factory(slug) if slug is not None else location_factory

    with pytest.raises(ValueError, match="project_dir is required"):
        config_paths.resolve_scoped_config_path(
            path=None,
            scope="project",
            project_dir=None,
            user_path=locations.user_path,
            project_relative_path=locations.project_relative_path,
            local_relative_path=locations.local_relative_path,
        )


def test_fixed_resource_path_prefers_an_explicit_path(tmp_path: Path) -> None:
    """An explicit file path wins even without a project directory."""
    locations = _module("goose_hints").HINTS_LOCATIONS
    explicit = tmp_path / "hints"
    resolved = config_paths.resolve_scoped_config_path(
        path=str(explicit),
        scope="project",
        project_dir=None,
        user_path=locations.user_path,
        project_relative_path=locations.project_relative_path,
    )
    assert resolved == str(explicit), "the resolver must preserve the explicit path"


@pytest.mark.parametrize("name", ["goose_skill", "deepseek_tui_skill"])
def test_skill_path_resolver_requires_a_project_dir(name: str) -> None:
    """Slug-addressed skills use the shared project-root validation."""
    skill = _module(name).SKILL
    with pytest.raises(ValueError, match="project_dir is required"):
        config_paths.resolve_slug_scoped_path(
            {
                "path": None,
                "scope": "project",
                "project_dir": None,
                "name": "Example Skill",
            },
            locations=skill.locations,
            slugify=agent_config_common.slugify,
        )


def test_skill_path_resolver_prefers_an_explicit_path(tmp_path: Path) -> None:
    """A skill's explicit path short-circuits slug and scope resolution."""
    skill = _module("goose_skill").SKILL
    explicit = tmp_path / "custom-skill"
    resolved = config_paths.resolve_slug_scoped_path(
        {
            "path": str(explicit),
            "scope": "project",
            "project_dir": None,
            "name": "Ignored Name",
        },
        locations=skill.locations,
        slugify=agent_config_common.slugify,
    )
    assert resolved == str(explicit), "the explicit directory must be preserved"


def test_goose_extension_validation_requires_a_present_type() -> None:
    """The extension domain validator reports a missing present-state type."""
    with pytest.raises(ValueError, match="type is required"):
        goose_extension_definition.validate_present_extension_params({
            "name": "example",
            "scope": "user",
            "state": "present",
        })


def test_deepseek_mcp_validation_requires_transport_and_command() -> None:
    """MCP validation distinguishes missing transport and stdio command."""
    with pytest.raises(ValueError, match="transport is required"):
        deepseek_tui_mcp_definition.validate_present_server_params({
            "name": "example",
            "state": "present",
        })
    with pytest.raises(ValueError, match="command is required"):
        deepseek_tui_mcp_definition.validate_present_server_params({
            "name": "example",
            "state": "present",
            "transport": "stdio",
        })


def test_deepseek_mcp_builder_renders_stdio_transport() -> None:
    """The pure server builder renders a stdio command."""
    rendered = deepseek_tui_mcp_definition.build_server_definition(
        deepseek_tui_mcp_definition.ServerParams(transport="stdio", command="mcp-demo")
    )
    assert rendered["transport"] == "stdio", "the selected transport must render"
    assert rendered["command"] == "mcp-demo", "the stdio command must render"


def test_goose_extension_builder_rejects_managed_extra_keys() -> None:
    """Operator extras cannot replace a managed extension field."""
    params = goose_extension_types.ExtensionParams(
        name="example",
        type="builtin",
        extra={"type": "stdio"},
    )
    with pytest.raises(ValueError, match="extra cannot override managed"):
        goose_extension_definition.build_extension_definition(params)


def test_goose_recipe_validator_requires_present_fields() -> None:
    """Recipe validation reports a missing description before rendering."""
    with pytest.raises(ValueError, match="description is required"):
        _module("goose_recipe")._validate_present_recipe_params({
            "state": "present",
            "instructions": "Run the workflow.",
        })


def test_goose_recipe_builder_rejects_managed_extra_keys() -> None:
    """Recipe extras cannot replace fields owned by the renderer."""
    recipe_module = _module("goose_recipe")
    params = recipe_module.RecipeParams(
        id="example",
        version="1.0.0",
        title="Example",
        description="A demonstration recipe.",
        instructions="Run the workflow.",
        extra={"description": "replacement"},
    )
    with pytest.raises(ValueError, match="extra cannot override managed"):
        recipe_module.build_recipe_document(params)


def test_goose_custom_provider_builder_rejects_managed_extra_keys() -> None:
    """Provider extras cannot replace a managed engine field."""
    with pytest.raises(ValueError, match="extra cannot override managed"):
        goose_provider_definition.build_provider_definition({
            "name": "example",
            "extra": {"engine": "openai"},
        })


def test_goose_custom_provider_builder_renders_plain_params() -> None:
    """A minimal provider mapping renders its name and engine."""
    rendered = goose_provider_definition.build_provider_definition({
        "name": "example",
        "engine": "openai",
    })
    assert rendered["name"] == "example", "the provider name must render"
    assert rendered["engine"] == "openai", "the provider engine must render"


def test_goose_plugin_builders_reject_invalid_domain_values() -> None:
    """Pure manifest and hook builders reject conflicting or incomplete data."""
    plugin_module = _module("goose_plugin")
    with pytest.raises(ValueError, match="manifest_extra cannot override"):
        plugin_module.build_plugin_manifest(
            name="example",
            version="1.0.0",
            description=None,
            manifest_extra={"name": "replacement"},
        )
    with pytest.raises(ValueError, match="each hook requires a 'command'"):
        plugin_module.build_hooks_document([{"event": "SessionStart"}])


def test_file_mode_parser_accepts_octal_and_rejects_garbage() -> None:
    """The shared pure parser accepts octal modes and rejects other text."""
    assert file_mode.parse_octal_mode(None) is None, "an absent mode stays unset"
    assert file_mode.parse_octal_mode("0644") == 0o644, "octal mode must be parsed"
    with pytest.raises(ValueError, match="mode must be an octal string"):
        file_mode.parse_octal_mode("rw-r--r--")


def test_coderabbit_positive_download_settings_is_pure() -> None:
    """The download-settings validator takes plain numbers and raises plainly."""
    validator = _module("coderabbit_cli")._positive_download_settings
    assert validator(3, 30.0) == (3, 30.0), (
        "a positive retry count and timeout must pass through unchanged"
    )
    with pytest.raises(ValueError, match="retries must be greater than zero"):
        validator(0, 30.0)
    with pytest.raises(ValueError, match="timeout must be greater than zero"):
        validator(3, 0.0)
