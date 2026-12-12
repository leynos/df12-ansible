"""JSON parse error coverage for shared agent config helpers."""

import re
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (
    manage_hook_json,
    manage_named_json_entry,
)


class FakeModule:
    """Minimal module double for shared-helper parse error tests."""

    check_mode = False

    def fail_json(self, msg: str, **kwargs: object) -> typ.NoReturn:
        """Raise the Ansible failure message as a plain exception."""
        raise RuntimeError(msg)


def test_manage_named_json_entry_reports_parse_error_path(tmp_path: Path) -> None:
    """Named JSON helpers convert malformed JSON into actionable failures."""
    path = tmp_path / "mcp.json"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(
        RuntimeError,
        match=rf"Failed to parse JSON file {re.escape(str(path))}",
    ):
        manage_named_json_entry(
            module=FakeModule(),
            path=str(path),
            root_key="mcpServers",
            name="firecrawl",
            desired={},
            state="present",
        )


def test_manage_hook_json_reports_parse_error_path(tmp_path: Path) -> None:
    """Hook JSON helpers convert malformed JSON into actionable failures."""
    path = tmp_path / "hooks.json"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(
        RuntimeError,
        match=rf"Failed to parse JSON file {re.escape(str(path))}",
    ):
        manage_hook_json(
            module=FakeModule(),
            path=str(path),
            event="Stop",
            matcher=None,
            desired_hook={"type": "command", "command": "echo done"},
            state="present",
            identity_keys=("command",),
        )
