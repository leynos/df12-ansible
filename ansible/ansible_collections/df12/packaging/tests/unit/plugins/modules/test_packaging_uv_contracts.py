"""Test uv package parsing and command failure contracts."""

from __future__ import annotations

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import uv_package_state
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    MissingBinaryModule,
    assert_equal,
)


def test_uv_tool_fails_when_tool_list_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ensure uv_tool surfaces stderr when the tool list command fails."""
    monkeypatch.setattr(uv_package_state, "run", lambda module, cmd: (1, "", "boom"))
    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_package_state.read_installed_tools(MissingBinaryModule(), "/usr/bin/uv")
    assert_equal(
        exc.value.args[0]["cmd"],
        ["/usr/bin/uv", "tool", "list"],
        "uv_tool should report failed tool-list command",
    )
    assert_equal(exc.value.args[0]["stderr"], "boom", "uv_tool should surface stderr")


def test_uv_tool_fails_when_binary_not_found() -> None:
    """Ensure resolve_binary raises when the uv executable is missing."""
    with pytest.raises(AnsibleFailJsonError) as exc:
        uv_package_state.resolve_binary(MissingBinaryModule(), "uv")
    assert "Could not find executable" in exc.value.args[0]["msg"], (
        "Expected failure message about missing executable when resolving uv binary"
    )
