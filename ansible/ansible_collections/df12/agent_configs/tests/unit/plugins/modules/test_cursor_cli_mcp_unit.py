"""Exercise Cursor CLI MCP server-definition helpers directly.

These tests cover the utility's required transport inputs, validation failures,
and the fields preserved for stdio and HTTP MCP definitions.  The helpers take
plain parameter mappings and raise ``ValueError``, so no Ansible module stub is
constructed and pytest asserts the exact exception message.  Run this focused
module with ``uv run pytest -q
ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_cursor_cli_mcp_unit.py``.
"""

from __future__ import annotations

import re
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.modules.cursor_cli_mcp import (
    build_server_definition,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.modules.cursor_cli_mcp import (
        CursorCliMcpServerParams,
    )


@pytest.mark.parametrize(
    ("params", "expected_message"),
    [
        pytest.param(
            {},
            "transport is required when state=present",
            id="missing-transport",
        ),
        pytest.param(
            {"transport": "stdio"},
            "command is required when transport=stdio",
            id="stdio-missing-command",
        ),
        pytest.param(
            {"transport": "http"},
            "url is required when transport is http or sse",
            id="http-missing-url",
        ),
        pytest.param(
            {"transport": "sse"},
            "url is required when transport is http or sse",
            id="sse-missing-url",
        ),
    ],
)
def test_build_server_definition_reports_invalid_configuration(
    params: CursorCliMcpServerParams, expected_message: str
) -> None:
    """Report exact failures for invalid MCP transport configurations.

    Parameters
    ----------
    params : CursorCliMcpServerParams
        Module parameters containing a missing or incomplete transport
        definition.
    expected_message : str
        Exact validation message expected from ``ValueError``.

    Asserted behaviour
    ------------------
    The helper raises ``ValueError`` and the test asserts its exact message.
    """
    with pytest.raises(ValueError, match=f"^{re.escape(expected_message)}$") as exc:
        build_server_definition(params)

    assert str(exc.value) == expected_message, "transport validation message changed"


def test_build_server_definition_returns_stdio_configuration() -> None:
    """Preserve command, arguments, and environment for a stdio server.

    Expected behaviour
    ------------------
    The helper returns the expected stdio definition mapping for valid
    ``command``, ``args``, and ``env`` inputs.
    """
    params: CursorCliMcpServerParams = {
        "transport": "stdio",
        "command": "context-pack",
        "args": ["--stdio"],
        "env": {"LOG_LEVEL": "info"},
    }

    expected_definition = {
        "command": "context-pack",
        "args": ["--stdio"],
        "env": {"LOG_LEVEL": "info"},
    }
    assert build_server_definition(params) == expected_definition, (
        "stdio server definition changed"
    )


def test_build_server_definition_returns_http_configuration() -> None:
    """Preserve the URL and request headers for an HTTP server.

    Expected behaviour
    ------------------
    The helper returns an HTTP definition containing the supplied ``url`` and
    ``headers`` fields.
    """
    params: CursorCliMcpServerParams = {
        "transport": "http",
        "url": "https://mcp.example.test",
        "headers": {"X-Client": "cursor"},
    }

    expected_definition = {
        "type": "http",
        "url": "https://mcp.example.test",
        "headers": {"X-Client": "cursor"},
    }
    assert build_server_definition(params) == expected_definition, (
        "HTTP server definition changed"
    )
