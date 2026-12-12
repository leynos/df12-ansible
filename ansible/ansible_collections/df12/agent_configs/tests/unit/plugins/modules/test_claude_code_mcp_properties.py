"""Property tests for ``claude_code_mcp`` configuration invariants.

Purpose
-------
Exercise the module's read-modify-write of ``.claude.json`` over generated
stdio definitions and pre-existing documents, rather than the fixed examples
in the neighbouring contract tests.

Utility
-------
The properties prove that an identical second present run is byte-stable, that
a real write preserves every unrelated top-level value and peer server, and
that removal deletes only the selected server. Each example allocates a fresh
temporary directory because pytest's function-scoped fixtures are shared by
every generated case in one ``@given`` test.

Invocation
----------
Run this module with pytest from the repository root, for example:
``pytest ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_claude_code_mcp_properties.py``.
"""

from __future__ import annotations

import json
import tempfile
import typing as typ
from contextlib import contextmanager
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import claude_code_mcp
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)
from hypothesis import assume, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from hypothesis.strategies import SearchStrategy

type JsonValue = (
    bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
)
type JsonObject = dict[str, JsonValue]
type StdioDefinition = dict[str, str | list[str] | dict[str, str]]


class StdioServerCase(typ.NamedTuple):
    """One generated ``state=present`` stdio server invocation."""

    name: str
    command: str
    args: list[str]
    env: dict[str, str]


# Surrogates cannot be encoded by the JSON harness, and a command must start
# with a non-whitespace character because the module refuses a falsy command.
# NUL is excluded because no process argument or environment value can carry
# one, and Ansible's module logging rejects it ("embedded null character")
# before the module under test runs, so such a case tests the harness only.
_SAFE_CHARACTER = st.characters(
    blacklist_categories=("Cs",), blacklist_characters="\x00"
)
_NON_WHITESPACE_CHARACTER = st.characters(
    blacklist_categories=("Cc", "Cs", "Zs", "Zl", "Zp")
)
_SERVER_NAME_STRATEGY: SearchStrategy[str] = st.text(
    alphabet=st.characters(whitelist_categories=("L", "N"), whitelist_characters="-_"),
    min_size=1,
    max_size=20,
)


@st.composite
def _nonblank_text(draw: st.DrawFn, max_size: int) -> str:
    """Return text that starts with a non-whitespace character."""
    first = draw(_NON_WHITESPACE_CHARACTER)
    tail = draw(st.text(alphabet=_SAFE_CHARACTER, max_size=max_size - 1))
    return f"{first}{tail}"


_COMMAND_STRATEGY: SearchStrategy[str] = _nonblank_text(max_size=30)
_ARGUMENT_STRATEGY: SearchStrategy[str] = st.text(alphabet=_SAFE_CHARACTER, max_size=20)
# Shell-style environment names; the module does not validate this shape, the
# restriction keeps the generated mappings representative of real definitions.
_ENV_KEY_STRATEGY: SearchStrategy[str] = st.from_regex(
    r"[A-Z_][A-Z0-9_]{0,15}", fullmatch=True
)
_ENV_VALUE_STRATEGY: SearchStrategy[str] = st.text(
    alphabet=_SAFE_CHARACTER, max_size=20
)
_ARGS_STRATEGY: SearchStrategy[list[str]] = st.lists(_ARGUMENT_STRATEGY, max_size=4)
_ENV_STRATEGY: SearchStrategy[dict[str, str]] = st.dictionaries(
    _ENV_KEY_STRATEGY, _ENV_VALUE_STRATEGY, max_size=4
)

_STDIO_CASE_STRATEGY: SearchStrategy[StdioServerCase] = st.builds(
    StdioServerCase,
    name=_SERVER_NAME_STRATEGY,
    command=_COMMAND_STRATEGY,
    args=_ARGS_STRATEGY,
    env=_ENV_STRATEGY,
)
_STDIO_DEFINITION_STRATEGY: SearchStrategy[JsonObject] = st.fixed_dictionaries({
    "command": _COMMAND_STRATEGY,
    "args": _ARGS_STRATEGY,
    "env": _ENV_STRATEGY,
})
_JSON_KEY_STRATEGY: SearchStrategy[str] = st.text(alphabet=_SAFE_CHARACTER, max_size=8)
_JSON_VALUE_STRATEGY: SearchStrategy[JsonValue] = st.recursive(
    st.one_of(
        st.none(),
        st.booleans(),
        st.integers(min_value=-(2**63), max_value=2**63 - 1),
        st.floats(allow_nan=False, allow_infinity=False),
        st.text(alphabet=_SAFE_CHARACTER, max_size=8),
    ),
    lambda children: st.one_of(
        st.lists(children, max_size=3),
        st.dictionaries(_JSON_KEY_STRATEGY, children, max_size=3),
    ),
    max_leaves=8,
)
_JSON_OBJECT_STRATEGY: SearchStrategy[JsonObject] = st.dictionaries(
    _JSON_KEY_STRATEGY, _JSON_VALUE_STRATEGY, max_size=3
)
_PEER_DEFINITION_STRATEGY: SearchStrategy[JsonValue] = st.one_of(
    _STDIO_DEFINITION_STRATEGY, _JSON_OBJECT_STRATEGY
)
_MCP_SERVERS_STRATEGY: SearchStrategy[JsonObject] = st.dictionaries(
    _SERVER_NAME_STRATEGY, _PEER_DEFINITION_STRATEGY, max_size=6
)
_UNRELATED_KEY_STRATEGY: SearchStrategy[str] = st.text(
    alphabet=_SAFE_CHARACTER, max_size=8
).filter(lambda key: key != "mcpServers")


@st.composite
def _seed_documents(draw: st.DrawFn) -> JsonObject:
    """Return a generated ``.claude.json`` document with optional peers."""
    unrelated = draw(st.dictionaries(_UNRELATED_KEY_STRATEGY, _JSON_VALUE_STRATEGY))
    peers = draw(st.one_of(st.none(), _MCP_SERVERS_STRATEGY))
    document = dict(unrelated)
    if peers is not None:
        document["mcpServers"] = peers
    return document


@contextmanager
def _isolated_config_path() -> cabc.Iterator[Path]:
    """Yield a ``.claude.json`` path inside a fresh per-example directory."""
    with tempfile.TemporaryDirectory() as raw_directory:
        yield Path(raw_directory) / ".claude.json"


def _seed_document(path: Path, document: JsonObject) -> None:
    """Write generated JSON as the pre-existing configuration."""
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")


def _read_bytes(path: Path) -> bytes:
    """Return the raw configuration bytes, which must not be empty."""
    content = path.read_bytes()
    assert content, "the module must publish a non-empty configuration document"
    return content


def _read_json(path: Path) -> JsonObject:
    """Return the configuration parsed as a JSON object."""
    return typ.cast("JsonObject", json.loads(path.read_text(encoding="utf-8")))


def _assert_json_equal(actual: JsonValue, expected: JsonValue, context: str) -> None:
    """Assert JSON equality while keeping booleans distinct from numbers."""
    actual_text = json.dumps(actual, sort_keys=True, ensure_ascii=True)
    expected_text = json.dumps(expected, sort_keys=True, ensure_ascii=True)
    if actual_text != expected_text:
        message = f"{context}: expected {expected!r}, got {actual!r}"
        raise AssertionError(message)


def _expected_definition(case: StdioServerCase) -> StdioDefinition:
    """Return the exact stdio definition the module must persist."""
    return {"command": case.command, "args": case.args, "env": case.env}


def _run_present(path: Path, case: StdioServerCase) -> dict[str, object]:
    """Run the module with one generated stdio definition."""
    return run_module(
        claude_code_mcp,
        {
            "name": case.name,
            "path": str(path),
            "state": "present",
            "transport": "stdio",
            "command": case.command,
            "args": case.args,
            "env": case.env,
        },
    )


def _run_absent(path: Path, name: str) -> dict[str, object]:
    """Run the module to remove one generated server name."""
    return run_module(
        claude_code_mcp, {"name": name, "path": str(path), "state": "absent"}
    )


def test_json_comparison_rejects_boolean_number_substitution() -> None:
    """A boolean flag must not compare equal to its numeric lookalike."""
    with pytest.raises(AssertionError, match="boolean flag"):
        _assert_json_equal({"flag": True}, {"flag": 1}, "boolean flag")


@given(case=_STDIO_CASE_STRATEGY, seed=st.one_of(st.none(), _seed_documents()))
@settings(max_examples=50, deadline=None)
def test_claude_code_mcp_present_is_idempotent(
    case: StdioServerCase, seed: JsonObject | None
) -> None:
    """An identical second present run reports no change and preserves bytes.

    Parameters
    ----------
    case : StdioServerCase
        Generated stdio name, command, arguments, and environment.
    seed : JsonObject or None
        Optional pre-existing document; ``None`` starts from a missing file.

    Notes
    -----
    Generated cases cover missing and pre-seeded documents. The first run
    creates the server, and the second must report ``changed=False`` without
    rewriting the file; a missing starting document must report the creation.
    """
    with _isolated_config_path() as path:
        if seed is not None:
            _seed_document(path, seed)
        initial = _run_present(path, case)
        first_bytes = _read_bytes(path)
        rerun = _run_present(path, case)
        second_bytes = _read_bytes(path)

    assert rerun["changed"] is False, (
        "an identical second present run must report changed=False"
    )
    assert second_bytes == first_bytes, (
        "an idempotent present run must leave the file byte-for-byte identical"
    )
    if seed is None:
        assert initial["changed"] is True, (
            "creating a server in a missing file must report changed=True"
        )


@given(case=_STDIO_CASE_STRATEGY, seed=_seed_documents())
@settings(max_examples=50, deadline=None)
def test_claude_code_mcp_present_preserves_unrelated_configuration(
    case: StdioServerCase, seed: JsonObject
) -> None:
    """Adding a server preserves every unrelated value and peer definition.

    Parameters
    ----------
    case : StdioServerCase
        Generated stdio name, command, arguments, and environment.
    seed : JsonObject
        Pre-existing document with unrelated keys and optional peers.

    Notes
    -----
    The generated document supplies unrelated top-level keys and zero or more
    peers under ``mcpServers``. A distinct target name is inserted, and the
    parsed document must keep each seed value while storing exactly the
    generated ``command``, ``args``, and ``env`` definition.
    """
    peers = typ.cast("JsonObject", seed.get("mcpServers", {}))
    assume(case.name not in peers)
    with _isolated_config_path() as path:
        _seed_document(path, seed)
        result = _run_present(path, case)
        rendered = _read_json(path)

    unrelated = {key: value for key, value in seed.items() if key != "mcpServers"}
    rendered_unrelated = {
        key: value for key, value in rendered.items() if key != "mcpServers"
    }
    rendered_peers = typ.cast("JsonObject", rendered["mcpServers"])
    expected = _expected_definition(case)
    assert result["changed"] is True, (
        "adding a distinct server to a seeded document must report changed=True"
    )
    _assert_json_equal(
        rendered_unrelated,
        unrelated,
        "every unrelated top-level configuration value must be preserved",
    )
    assert set(rendered) - set(seed) <= {"mcpServers"}, (
        "the only new top-level key may be mcpServers"
    )
    assert set(rendered_peers) == set(peers) | {case.name}, (
        "the server collection must contain every peer and the new server"
    )
    for peer_name, peer_definition in peers.items():
        _assert_json_equal(
            rendered_peers[peer_name],
            peer_definition,
            f"pre-existing server {peer_name!r} must be unchanged",
        )
    _assert_json_equal(
        rendered_peers[case.name],
        expected,
        "the stored server definition must be exactly command, args, and env",
    )
    assert "type" not in typ.cast("JsonObject", rendered_peers[case.name]), (
        "a stdio definition must not acquire a transport type key"
    )
    _assert_json_equal(
        typ.cast("JsonValue", result["server"]),
        expected,
        "the returned server payload must equal the stored definition",
    )


@given(
    case=_STDIO_CASE_STRATEGY,
    seed=_seed_documents(),
    target=_PEER_DEFINITION_STRATEGY,
)
@settings(max_examples=50, deadline=None)
def test_claude_code_mcp_absent_removes_only_target(
    case: StdioServerCase, seed: JsonObject, target: JsonValue
) -> None:
    """Removing a server deletes only its key and is then idempotent.

    Parameters
    ----------
    case : StdioServerCase
        Generated stdio name, command, arguments, and environment.
    seed : JsonObject
        Pre-existing document whose peers and unrelated values must survive.
    target : JsonValue
        Definition seeded for the server removed by the test.

    Notes
    -----
    The seed keeps its unrelated top-level values, zero or more peers under
    ``mcpServers``, and a distinct target entry. Removal must preserve every
    peer, drop ``mcpServers`` when no peers remain, and make a repeated
    removal report ``changed=False`` with identical bytes.
    """
    peers = typ.cast("JsonObject", seed.get("mcpServers", {}))
    assume(case.name not in peers)
    seeded = {**seed, "mcpServers": {**peers, case.name: target}}
    with _isolated_config_path() as path:
        _seed_document(path, seeded)
        removed = _run_absent(path, case.name)
        first_bytes = _read_bytes(path)
        rendered = _read_json(path)
        repeated = _run_absent(path, case.name)
        second_bytes = _read_bytes(path)

    unrelated = {key: value for key, value in seed.items() if key != "mcpServers"}
    rendered_unrelated = {
        key: value for key, value in rendered.items() if key != "mcpServers"
    }
    assert removed["changed"] is True, (
        "removing an existing server must report changed=True"
    )
    _assert_json_equal(
        rendered_unrelated,
        unrelated,
        "every unrelated top-level configuration value must be preserved",
    )
    assert case.name not in typ.cast("JsonObject", rendered.get("mcpServers", {})), (
        "the selected server key must be absent after removal"
    )
    if peers:
        _assert_json_equal(
            typ.cast("JsonValue", rendered.get("mcpServers")),
            peers,
            "every peer server must be preserved after removal",
        )
    else:
        assert "mcpServers" not in rendered, (
            "the empty server collection must be removed with its last entry"
        )
    assert repeated["changed"] is False, (
        "a repeated absent run must report changed=False"
    )
    assert second_bytes == first_bytes, (
        "a repeated absent run must leave the file byte-for-byte identical"
    )
