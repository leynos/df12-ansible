"""Property tests for Goose extension transport invariants."""

import json
import typing as typ
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
import yaml
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    goose_extension_definition,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    goose_extension,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)
from hypothesis import given, settings
from hypothesis import strategies as st

SAFE_TEXT = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_/.",
    min_size=1,
    max_size=16,
)
STRING_MAPPINGS = st.dictionaries(SAFE_TEXT, SAFE_TEXT, max_size=4)
NON_EMPTY_HEADER_MAPPINGS = st.dictionaries(
    SAFE_TEXT,
    SAFE_TEXT,
    min_size=1,
    max_size=4,
)
WHITESPACE_ONLY_URIS = st.text(alphabet=" \t\r\n", min_size=1, max_size=16)
INVALID_HEADER_VALUES = st.one_of(st.none(), st.booleans(), st.integers())
# dump_yaml escapes YAML line-break code points, so the full character domain
# survives a dump/reload round trip.
YAML_ROUND_TRIP_TEXT = st.text(max_size=16)


@st.composite
def _invalid_header_mappings(draw: st.DrawFn) -> dict[object, object]:
    """Generate a mapping with a normalised non-string key or a non-string value."""
    if draw(st.booleans()):
        return {draw(INVALID_HEADER_VALUES): draw(YAML_ROUND_TRIP_TEXT)}
    return {draw(SAFE_TEXT): draw(INVALID_HEADER_VALUES)}


@given(headers=NON_EMPTY_HEADER_MAPPINGS)
@settings(deadline=None)
def test_streamable_http_headers_validate_and_are_preserved(
    headers: dict[str, str],
) -> None:
    """Valid Streamable HTTP headers persist through the public module interface."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / "config.yaml"
        result = run_module(
            goose_extension,
            {
                "name": "deepwiki",
                "path": str(path),
                "type": "streamable_http",
                "uri": "https://mcp.deepwiki.com/mcp",
                "headers": headers,
            },
        )
        rendered = yaml.safe_load(path.read_text())

        expected_extension = {
            "type": "streamable_http",
            "name": "deepwiki",
            "uri": "https://mcp.deepwiki.com/mcp",
            "headers": dict.fromkeys(headers, "REDACTED"),
        }
        assert result["extension"] == expected_extension, (
            "module results must redact persisted Streamable HTTP headers"
        )
        assert rendered["extensions"]["deepwiki"]["headers"] == headers, (
            "managed YAML must retain valid Streamable HTTP headers"
        )


@given(headers=_invalid_header_mappings())
@settings(deadline=None)
def test_header_validator_rejects_generated_non_string_entries(
    headers: dict[object, object],
) -> None:
    """Public module handling preserves header-value validation boundaries."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / "config.yaml"
        arguments: dict[str, object] = {
            "name": "deepwiki",
            "path": str(path),
            "type": "streamable_http",
            "uri": "https://mcp.deepwiki.com/mcp",
            "headers": headers,
        }
        if any(not isinstance(value, str) for value in headers.values()):
            assert_module_fails(
                goose_extension,
                arguments,
                "headers keys and values must be strings",
            )
            return

        result = run_module(goose_extension, arguments)
        rendered = yaml.safe_load(path.read_text())
        public_headers = typ.cast("dict[str, str]", json.loads(json.dumps(headers)))
        extension = typ.cast("dict[str, object]", result["extension"])

        assert extension["headers"] == dict.fromkeys(public_headers, "REDACTED"), (
            "module results must redact JSON-normalised generated header keys"
        )
        assert rendered["extensions"]["deepwiki"]["headers"] == public_headers, (
            "managed YAML must retain JSON-normalised generated header keys"
        )


def test_next_line_header_value_survives_yaml_round_trip() -> None:
    """A U+0085 header value is persisted exactly, not folded into a space.

    Regression for the ``headers={None: U+0085}`` example found by the
    property test above: the ``None`` key is JSON-normalised to ``"null"``
    by module argument transport, and the shared YAML writer must not let
    PyYAML's YAML 1.1 line-break handling alter the value.
    """
    with TemporaryDirectory() as directory:
        path = Path(directory) / "config.yaml"
        result = run_module(
            goose_extension,
            {
                "name": "deepwiki",
                "path": str(path),
                "type": "streamable_http",
                "uri": "https://mcp.deepwiki.com/mcp",
                "headers": {None: "\x85"},
            },
        )
        rendered = yaml.safe_load(path.read_text())

        extension = typ.cast("dict[str, object]", result["extension"])
        assert extension["headers"] == {"null": "REDACTED"}, (
            "module results must redact the JSON-normalised header key"
        )
        assert rendered["extensions"]["deepwiki"]["headers"] == {"null": "\x85"}, (
            "managed YAML must persist U+0085 exactly rather than as a space"
        )


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(["Authorization"], id="list"),
        pytest.param("Authorization: token", id="str"),
        pytest.param(None, id="none"),
        pytest.param(3, id="int"),
    ],
)
def test_header_validator_rejects_non_dictionary_values(value: object) -> None:
    """A non-dictionary headers argument fails before any entry inspection."""
    with pytest.raises(TypeError, match=r"^headers must be a dictionary$"):
        goose_extension_definition.validate_headers_argument(value)


def test_header_validator_returns_valid_headers_unchanged() -> None:
    """Valid headers are returned as-is, without copying or coercing entries."""
    headers = {"Authorization": "Bearer token", "X-Trace": "abc"}

    validated = goose_extension_definition.validate_headers_argument(headers)

    assert validated is headers, "the validator must not copy the header mapping"
    assert validated == {"Authorization": "Bearer token", "X-Trace": "abc"}, (
        "valid header entries must survive validation unchanged"
    )


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param({1: "value"}, id="non-string-key"),
        pytest.param({"X-Retry": 3}, id="non-string-value"),
    ],
)
def test_header_validator_rejects_non_string_entries(
    headers: dict[object, object],
) -> None:
    """Non-string header keys and values are rejected by the validator."""
    with pytest.raises(TypeError, match=r"^headers keys and values must be strings$"):
        goose_extension_definition.validate_headers_argument(headers)


@given(uri=WHITESPACE_ONLY_URIS)
@settings(deadline=None)
def test_streamable_http_validator_rejects_generated_whitespace_uris(
    uri: str,
) -> None:
    """The public module rejects whitespace-only Streamable HTTP URIs."""
    with TemporaryDirectory() as directory:
        assert_module_fails(
            goose_extension,
            {
                "name": "deepwiki",
                "path": str(Path(directory) / "config.yaml"),
                "type": "streamable_http",
                "uri": uri,
            },
            "uri is required when type=streamable_http",
        )


@given(uri=SAFE_TEXT)
@settings(deadline=None)
def test_streamable_http_validator_accepts_generated_non_whitespace_uris(
    uri: str,
) -> None:
    """The public module persists non-whitespace Streamable HTTP URIs."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / "config.yaml"
        result = run_module(
            goose_extension,
            {
                "name": "deepwiki",
                "path": str(path),
                "type": "streamable_http",
                "uri": uri,
            },
        )
        rendered = yaml.safe_load(path.read_text())

        extension = typ.cast("dict[str, object]", result["extension"])
        assert extension["uri"] == uri, (
            f"expected public module result URI {uri!r}, got {result['extension']!r}"
        )
        assert rendered["extensions"]["deepwiki"]["uri"] == uri, (
            f"expected persisted YAML URI {uri!r}, got {rendered!r}"
        )


@given(
    name=SAFE_TEXT,
    command=SAFE_TEXT,
    args=st.lists(SAFE_TEXT, max_size=4),
    envs=STRING_MAPPINGS,
)
@settings(deadline=None)
def test_stdio_definition_projects_only_stdio_fields(
    name: str,
    command: str,
    args: list[str],
    envs: dict[str, str],
) -> None:
    """Public stdio definitions exclude Streamable HTTP-only fields."""
    expected_definition = {
        "type": "stdio",
        "name": name,
        "cmd": command,
        "args": args,
        "envs": envs,
    }
    with TemporaryDirectory() as directory:
        path = Path(directory) / "config.yaml"
        result = run_module(
            goose_extension,
            {
                "name": name,
                "path": str(path),
                "type": "stdio",
                "cmd": command,
                "args": args,
                "envs": envs,
                "uri": "https://mcp.deepwiki.com/mcp",
                "headers": {"X-Ignored": "value"},
            },
        )
        rendered = yaml.safe_load(path.read_text())

        assert result["extension"] == expected_definition, (
            "public stdio results must project only stdio fields"
        )
        assert rendered["extensions"][name] == expected_definition, (
            "persisted stdio definitions must project only stdio fields"
        )


@given(name=SAFE_TEXT, uri=SAFE_TEXT, envs=STRING_MAPPINGS, headers=STRING_MAPPINGS)
@settings(deadline=None)
def test_streamable_http_definition_projects_optional_mappings(
    name: str,
    uri: str,
    envs: dict[str, str],
    headers: dict[str, str],
) -> None:
    """Public Streamable HTTP definitions omit empty optional mappings."""
    with TemporaryDirectory() as directory:
        path = Path(directory) / "config.yaml"
        result = run_module(
            goose_extension,
            {
                "name": name,
                "path": str(path),
                "type": "streamable_http",
                "cmd": "ignored-command",
                "args": ["--ignored"],
                "uri": uri,
                "envs": envs,
                "headers": headers,
            },
        )
        rendered = yaml.safe_load(path.read_text())
        extension = typ.cast("dict[str, object]", result["extension"])
        persisted_extension = rendered["extensions"][name]

        assert extension["type"] == "streamable_http", (
            "expected a public Streamable HTTP extension result"
        )
        assert extension["name"] == name, "public extension result must preserve name"
        assert extension["uri"] == uri, "public extension result must preserve URI"
        assert ("envs" in extension) is bool(envs), (
            "public Streamable HTTP results must omit empty envs"
        )
        assert ("headers" in extension) is bool(headers), (
            "public Streamable HTTP results must omit empty headers"
        )
        assert "cmd" not in extension and "args" not in extension, (
            "public Streamable HTTP results must exclude stdio-only fields"
        )
        assert ("envs" in persisted_extension) is bool(envs), (
            "persisted Streamable HTTP definitions must omit empty envs"
        )
        assert ("headers" in persisted_extension) is bool(headers), (
            "persisted Streamable HTTP definitions must omit empty headers"
        )
        assert "cmd" not in persisted_extension and "args" not in persisted_extension, (
            "persisted Streamable HTTP definitions must exclude stdio-only fields"
        )


@given(name=SAFE_TEXT)
@settings(deadline=None)
def test_builtin_definition_excludes_transport_specific_fields(
    name: str,
) -> None:
    """Public builtin definitions contain no transport-specific fields."""
    expected_definition = {"type": "builtin", "name": name}
    with TemporaryDirectory() as directory:
        path = Path(directory) / "config.yaml"
        result = run_module(
            goose_extension,
            {
                "name": name,
                "path": str(path),
                "type": "builtin",
                "cmd": "ignored-command",
                "args": ["--ignored"],
                "envs": {"IGNORED": "value"},
                "uri": "https://mcp.deepwiki.com/mcp",
                "headers": {"X-Ignored": "value"},
            },
        )
        rendered = yaml.safe_load(path.read_text())

        assert result["extension"] == expected_definition, (
            "public builtin results must exclude transport-specific fields"
        )
        assert rendered["extensions"][name] == expected_definition, (
            "persisted builtin definitions must exclude transport-specific fields"
        )
