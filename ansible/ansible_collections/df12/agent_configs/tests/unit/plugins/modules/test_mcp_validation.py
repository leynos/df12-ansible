"""Validate MCP server parameters without Ansible test infrastructure.

The MCP modules share two domain rules: a server definition needs a transport,
a command for a stdio transport, or a URL for a network transport, and the
transport has to be one the module supports.  Each case below passes a plain
dictionary to the module's ``validate_*`` helper and
asserts the exact ``ValueError`` message an operator would see, so no
``AnsibleModule``, mock module, or Ansible fixture is constructed anywhere in
this file.  The helpers are what ``main()`` translates into ``fail_json``, so
these messages are the module's operator-facing contract.

Run this focused module with ``uv run pytest -q
ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_mcp_validation.py``.
"""

from __future__ import annotations

import collections.abc as cabc

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    codex_mcp_server,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_mcp,
    cursor_cli_mcp,
    factory_droid_mcp,
)

_HTTP_ONLY_MSG = "url is required when transport=http"
_HTTP_OR_SSE_MSG = "url is required when transport is http or sse"
_TRANSPORT_REQUIRED_MSG = "transport is required when state=present"
_COMMAND_REQUIRED_MSG = "command is required when transport=stdio"
_TRANSPORT_CHOICES_MSG = "transport must be one of: %s"
_HTTP_OR_SSE_CHOICES = "stdio, http, sse"
_HTTP_ONLY_CHOICES = "stdio, http"

_HTTP_OR_SSE_MODULES = ("claude", "cursor")
_HTTP_ONLY_MODULES = ("codex", "factory")

# The table is heterogeneous by construction: each module validates against its
# own TypedDict contract, so the validators are erased to their shared shape
# here and each module's precise contract is checked by that module's own tests
# instead.
_VALIDATORS: dict[str, cabc.Callable[..., None]] = {
    "claude": claude_code_mcp.validate_server_definition_params,
    "codex": codex_mcp_server.validate_server_definition_params,
    "cursor": cursor_cli_mcp.validate_server_definition_params,
    "factory": factory_droid_mcp.validate_server_definition_params,
}


def _assert_rejects(
    validator: cabc.Callable[..., None],
    params: cabc.Mapping[str, object],
    expected_message: str,
) -> None:
    """Assert a validator rejects ``params`` with exactly ``expected_message``.

    The message is anchored at both ends, so a shorter message that merely
    contains the expected text does not pass.
    """
    with pytest.raises(ValueError, match=f"^{expected_message}$"):
        validator(params)


@pytest.mark.parametrize("module_name", sorted(_VALIDATORS))
def test_validate_reports_missing_transport(module_name: str) -> None:
    """Report a definition built with no transport at all.

    An empty mapping reaches the transport check first, so every MCP
    validator raises ``ValueError`` carrying
    ``transport is required when state=present``.
    """
    _assert_rejects(_VALIDATORS[module_name], {}, _TRANSPORT_REQUIRED_MSG)


@pytest.mark.parametrize("module_name", sorted(_VALIDATORS))
def test_validate_reports_missing_command_for_stdio(module_name: str) -> None:
    """Report a stdio transport that names no command.

    A stdio definition carries an executable rather than a URL, so
    ``command is required when transport=stdio`` is the only rule that can
    reject this input.
    """
    _assert_rejects(
        _VALIDATORS[module_name], {"transport": "stdio"}, _COMMAND_REQUIRED_MSG
    )


@pytest.mark.parametrize("module_name", _HTTP_OR_SSE_MODULES)
@pytest.mark.parametrize("transport", ["http", "sse"])
def test_validate_reports_missing_url_for_network_transports(
    module_name: str, transport: str
) -> None:
    """Report a network transport that names no URL.

    The Claude Code and Cursor CLI modules handle ``http`` and ``sse`` through
    one branch, so both transports raise ``ValueError`` carrying the shared
    ``url is required when transport is http or sse`` message.
    """
    _assert_rejects(
        _VALIDATORS[module_name], {"transport": transport}, _HTTP_OR_SSE_MSG
    )


@pytest.mark.parametrize("module_name", _HTTP_ONLY_MODULES)
def test_validate_reports_missing_url_for_http(module_name: str) -> None:
    """Report an HTTP transport that names no URL.

    The Codex CLI and Factory Droid modules never accept ``sse``, so their
    message names ``transport=http`` alone rather than the pair.
    """
    _assert_rejects(_VALIDATORS[module_name], {"transport": "http"}, _HTTP_ONLY_MSG)


@pytest.mark.parametrize(
    ("module_name", "transport", "choices"),
    [
        pytest.param(
            "claude", "websocket", _HTTP_OR_SSE_CHOICES, id="claude-websocket"
        ),
        pytest.param(
            "cursor", "websocket", _HTTP_OR_SSE_CHOICES, id="cursor-websocket"
        ),
        pytest.param("codex", "sse", _HTTP_ONLY_CHOICES, id="codex-sse"),
        pytest.param("factory", "sse", _HTTP_ONLY_CHOICES, id="factory-sse"),
    ],
)
def test_validate_reports_unsupported_transport(
    module_name: str, transport: str, choices: str
) -> None:
    """Report a transport the module does not support.

    ``command`` and ``url`` are both supplied, so without the membership check
    no other rule can reject this input and the test fails with
    ``DID NOT RAISE`` instead.  The table crosses both variables: every module
    rejects ``websocket``, while ``sse`` is fed to the HTTP-only modules to
    prove each module checks its own supported set rather than sharing one
    wholesale.  ``choices`` is the comma-separated list the message must name.
    """
    _assert_rejects(
        _VALIDATORS[module_name],
        {"transport": transport, "command": "server", "url": "https://mcp.test"},
        _TRANSPORT_CHOICES_MSG % choices,
    )


@pytest.mark.parametrize("module_name", _HTTP_OR_SSE_MODULES)
def test_validate_accepts_sse_transport(module_name: str) -> None:
    """Accept an SSE transport that carries a URL.

    This is the negative control for the rejection cases above: a supported
    set truncated to ``stdio`` and ``http`` would reject ``sse`` here while
    still passing every other test in the module.
    """
    params: cabc.Mapping[str, object] = {
        "transport": "sse",
        "url": "https://mcp.test",
    }

    assert _VALIDATORS[module_name](params) is None, (
        f"{module_name} rejected a complete sse definition"
    )


@pytest.mark.parametrize("module_name", sorted(_VALIDATORS))
@pytest.mark.parametrize(
    "params",
    [
        pytest.param({"transport": "stdio", "command": "server"}, id="stdio"),
        pytest.param({"transport": "http", "url": "https://mcp.test"}, id="http"),
    ],
)
def test_validate_accepts_complete_transports(
    module_name: str, params: cabc.Mapping[str, object]
) -> None:
    """Accept complete stdio and HTTP definitions.

    The validator returns ``None`` and raises nothing, which is the negative
    control for the failure cases above: a validator that rejected every input
    would fail here.
    """
    assert _VALIDATORS[module_name](params) is None, (
        f"{module_name} rejected a complete {params['transport']} definition"
    )


def test_mcp_defaults_are_independent_between_definitions() -> None:
    """Do not share mutable empty defaults across built server definitions."""
    params = {"transport": "stdio", "command": "server"}

    first = factory_droid_mcp.build_server_definition(params)
    second = factory_droid_mcp.build_server_definition(params)

    assert first["args"] is not second["args"], (
        "Each server definition must own its args list."
    )
    assert first["env"] is not second["env"], (
        "Each server definition must own its environment mapping."
    )
    first["env"]["MARKER"] = "changed"
    assert second["env"] == {}, "Mutating one definition must not affect another."
