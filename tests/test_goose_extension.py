"""Unit tests for the goose_extension module."""

import collections.abc as cabc
import typing as typ
from pathlib import Path

import pytest
import yaml
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    goose_extension_definition,
    goose_extension_types,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    goose_extension,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_module_runner import run_module
from test_yaml_task_utils import load_yaml_mapping

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
        _ModuleEntryPoint,
    )


class GooseConfig(typ.TypedDict, total=False):
    """Shape of a goose ``config.yaml`` document used in these tests."""

    GOOSE_PROVIDER: str
    GOOSE_MODEL: str
    extensions: dict[str, dict[str, object]]


def _read_yaml(path: Path) -> GooseConfig:
    """Return the parsed, validated YAML mapping at *path*."""
    return typ.cast("GooseConfig", load_yaml_mapping(path))


class TestGooseExtension:
    """Exercise the goose extension contract."""

    def test_extension_present_writes_stdio_shape(self, tmp_path: Path) -> None:
        """A present stdio extension is written under extensions.<name>."""
        config = tmp_path / "config.yaml"
        result = run_module(
            goose_extension,
            {
                "path": str(config),
                "name": "firecrawl",
                "type": "stdio",
                "cmd": "firecrawl-mcp",
                "args": ["--stdio"],
                "envs": {"LOG_LEVEL": "info"},
                "timeout": 300,
            },
        )
        assert result["changed"] is True, "Assertion condition failed"
        expected_extension_document = {
            "extensions": {
                "firecrawl": {
                    "type": "stdio",
                    "name": "firecrawl",
                    "cmd": "firecrawl-mcp",
                    "args": ["--stdio"],
                    "envs": {"LOG_LEVEL": "info"},
                    "timeout": 300,
                }
            }
        }
        assert _read_yaml(config) == expected_extension_document, (
            "Assertion condition failed"
        )

    def test_extension_builtin_shape(self, tmp_path: Path) -> None:
        """A builtin extension omits stdio-only keys."""
        config = tmp_path / "config.yaml"
        run_module(
            goose_extension,
            {
                "path": str(config),
                "name": "developer",
                "type": "builtin",
                "enabled": True,
            },
        )
        assert _read_yaml(config)["extensions"]["developer"] == {
            "type": "builtin",
            "name": "developer",
            "enabled": True,
        }, "Assertion condition failed"

    def test_extension_is_idempotent(self, tmp_path: Path) -> None:
        """A second identical run reports no change."""
        config = tmp_path / "config.yaml"
        args: dict[str, object] = {
            "path": str(config),
            "name": "firecrawl",
            "type": "stdio",
            "cmd": "firecrawl-mcp",
        }
        assert run_module(goose_extension, args)["changed"] is True, (
            "Assertion condition failed"
        )
        assert run_module(goose_extension, args)["changed"] is False, (
            "Assertion condition failed"
        )

    def test_extension_preserves_unrelated_keys(self, tmp_path: Path) -> None:
        """Managing one extension preserves sibling keys and extensions."""
        config = tmp_path / "config.yaml"
        config.write_text(
            yaml.safe_dump({
                "GOOSE_PROVIDER": "openai",
                "GOOSE_MODEL": "gpt-4o",
                "extensions": {
                    "developer": {"type": "builtin", "name": "developer"},
                },
            }),
            encoding="utf-8",
        )
        run_module(
            goose_extension,
            {
                "path": str(config),
                "name": "firecrawl",
                "type": "stdio",
                "cmd": "firecrawl-mcp",
            },
        )
        data = _read_yaml(config)
        assert data["GOOSE_PROVIDER"] == "openai", "Assertion condition failed"
        assert data["GOOSE_MODEL"] == "gpt-4o", "Assertion condition failed"
        assert set(data["extensions"]) == {"developer", "firecrawl"}, (
            "Assertion condition failed"
        )

    def test_extension_absent_removes_only_target(self, tmp_path: Path) -> None:
        """Removing one extension leaves the others intact."""
        config = tmp_path / "config.yaml"
        run_module(
            goose_extension,
            {"path": str(config), "name": "developer", "type": "builtin"},
        )
        run_module(
            goose_extension,
            {"path": str(config), "name": "firecrawl", "type": "stdio", "cmd": "x"},
        )
        result = run_module(
            goose_extension,
            {"path": str(config), "name": "firecrawl", "state": "absent"},
        )
        assert result["changed"] is True, "Assertion condition failed"
        assert set(_read_yaml(config)["extensions"]) == {"developer"}, (
            "Assertion condition failed"
        )

    @pytest.mark.parametrize(
        ("extension_args", "extra"),
        [
            (
                {
                    "name": "firecrawl",
                    "type": "stdio",
                    "cmd": "firecrawl-mcp",
                },
                {"cmd": "evil"},
            ),
            (
                {
                    "name": "deepwiki",
                    "type": "streamable_http",
                    "uri": "https://mcp.deepwiki.com/mcp",
                },
                {"uri": "https://override.invalid/mcp"},
            ),
            (
                {
                    "name": "deepwiki",
                    "type": "streamable_http",
                    "uri": "https://mcp.deepwiki.com/mcp",
                },
                {"headers": {"X-Override": "value"}},
            ),
        ],
        ids=("cmd", "uri", "headers"),
    )
    def test_extension_extra_cannot_override_managed_fields(
        self,
        tmp_path: Path,
        extension_args: dict[str, object],
        extra: dict[str, object],
    ) -> None:
        """The extra mapping may not replace managed extension keys."""
        config = tmp_path / "config.yaml"
        module_test_utils.assert_module_fails(
            typ.cast("_ModuleEntryPoint", goose_extension),
            {
                "path": str(config),
                **extension_args,
                "extra": extra,
            },
            "extra cannot override managed extension fields",
        )

    def test_extension_stdio_requires_cmd(self, tmp_path: Path) -> None:
        """A stdio extension without cmd fails."""
        config = tmp_path / "config.yaml"
        module_test_utils.assert_module_fails(
            typ.cast("_ModuleEntryPoint", goose_extension),
            {"path": str(config), "name": "firecrawl", "type": "stdio"},
            "cmd",
        )


@pytest.mark.parametrize(
    ("builder", "params", "expected"),
    [
        (
            goose_extension_definition._build_stdio_extension_definition,
            goose_extension_types.ExtensionParams(
                name="context-pack",
                type="stdio",
                cmd="mcp-context-pack",
                args=["--stdio"],
                envs={"LOG_LEVEL": "info"},
            ),
            {
                "type": "stdio",
                "name": "context-pack",
                "cmd": "mcp-context-pack",
                "args": ["--stdio"],
                "envs": {"LOG_LEVEL": "info"},
            },
        ),
        (
            goose_extension_definition._build_streamable_http_extension_definition,
            goose_extension_types.ExtensionParams(
                name="deepwiki",
                type="streamable_http",
                uri="https://mcp.deepwiki.com/mcp",
                envs={"LOG_LEVEL": "info"},
                headers={"X-Client": "dev-env-rocky"},
            ),
            {
                "type": "streamable_http",
                "name": "deepwiki",
                "uri": "https://mcp.deepwiki.com/mcp",
                "envs": {"LOG_LEVEL": "info"},
                "headers": {"X-Client": "dev-env-rocky"},
            },
        ),
        (
            goose_extension_definition._build_builtin_extension_definition,
            goose_extension_types.ExtensionParams(name="developer", type="builtin"),
            {"type": "builtin", "name": "developer"},
        ),
    ],
)
def test_transport_extension_definition_builders(
    builder: cabc.Callable[
        [goose_extension_types.ExtensionParams],
        goose_extension_types.ExtensionDefinition,
    ],
    params: goose_extension_types.ExtensionParams,
    expected: goose_extension_types.ExtensionDefinition,
) -> None:
    """Each transport builder emits only its transport-specific fields."""
    assert builder(params) == expected, (
        f"{builder!r} produced an unexpected transport definition"
    )


def test_extension_streamable_http_shape(tmp_path: Path) -> None:
    """A Streamable HTTP extension uses goose's native URI field."""
    config = tmp_path / "config.yaml"
    result = run_module(
        goose_extension,
        {
            "path": str(config),
            "name": "deepwiki",
            "type": "streamable_http",
            "uri": "https://mcp.deepwiki.com/mcp",
            "envs": {"LOG_LEVEL": "info"},
            "headers": {"X-Client": "dev-env-rocky"},
            "timeout": 300,
        },
    )
    assert result["changed"] is True, "Assertion condition failed"
    expected_extension = {
        "type": "streamable_http",
        "name": "deepwiki",
        "uri": "https://mcp.deepwiki.com/mcp",
        "envs": {"LOG_LEVEL": "info"},
        "headers": {"X-Client": "dev-env-rocky"},
        "timeout": 300,
    }
    assert _read_yaml(config)["extensions"]["deepwiki"] == expected_extension, (
        "Assertion condition failed"
    )
    extension = typ.cast("dict[str, object]", result["extension"])
    assert extension["headers"] == {"X-Client": "REDACTED"}, (
        "streamable HTTP header values must be redacted from module results"
    )


def test_extension_streamable_http_omits_empty_mappings(tmp_path: Path) -> None:
    """A Streamable HTTP extension omits empty environment and header mappings."""
    config = tmp_path / "config.yaml"
    run_module(
        goose_extension,
        {
            "path": str(config),
            "name": "deepwiki",
            "type": "streamable_http",
            "uri": "https://mcp.deepwiki.com/mcp",
        },
    )
    assert _read_yaml(config)["extensions"]["deepwiki"] == {
        "type": "streamable_http",
        "name": "deepwiki",
        "uri": "https://mcp.deepwiki.com/mcp",
    }, "streamable HTTP extensions must omit empty envs and headers"


@pytest.mark.parametrize("uri_args", [{}, {"uri": ""}, {"uri": "   "}])
def test_extension_streamable_http_requires_uri(
    tmp_path: Path,
    uri_args: dict[str, str],
) -> None:
    """A present Streamable HTTP extension requires a non-empty URI."""
    config = tmp_path / "config.yaml"
    module_test_utils.assert_module_fails(
        typ.cast("_ModuleEntryPoint", goose_extension),
        {
            "path": str(config),
            "name": "deepwiki",
            "type": "streamable_http",
            **uri_args,
        },
        "uri",
    )


def test_extension_streamable_http_absent_does_not_require_uri(
    tmp_path: Path,
) -> None:
    """A typed Streamable HTTP removal does not require a URI."""
    config = tmp_path / "config.yaml"
    run_module(
        goose_extension,
        {
            "path": str(config),
            "name": "deepwiki",
            "type": "streamable_http",
            "uri": "https://mcp.deepwiki.com/mcp",
        },
    )
    result = run_module(
        goose_extension,
        {
            "path": str(config),
            "name": "deepwiki",
            "type": "streamable_http",
            "state": "absent",
        },
    )
    assert result["changed"] is True, (
        "removing an existing streamable HTTP extension must report a change"
    )
    assert "deepwiki" not in _read_yaml(config).get("extensions", {}), (
        "removing a streamable HTTP extension without a URI must remove it"
    )


def test_extension_streamable_http_rejects_non_string_headers(tmp_path: Path) -> None:
    """A Streamable HTTP extension rejects non-string header entries."""
    config = tmp_path / "config.yaml"
    module_test_utils.assert_module_fails(
        typ.cast("_ModuleEntryPoint", goose_extension),
        {
            "path": str(config),
            "name": "deepwiki",
            "type": "streamable_http",
            "uri": "https://mcp.deepwiki.com/mcp",
            "headers": {"X-Retry": 3},
        },
        "headers keys and values must be strings",
    )


def test_extension_header_validator_rejects_non_string_keys() -> None:
    """The Ansible argument-type validator rejects non-string header keys."""
    with pytest.raises(TypeError, match="headers keys and values must be strings"):
        goose_extension_definition.validate_headers_argument({1: "value"})
