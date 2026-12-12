"""Unit tests for the goose_plugin module."""

import json
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.modules import goose_plugin
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_module_runner import run_module

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
        _ModuleEntryPoint,
    )


class TestGoosePlugin:
    """Exercise the goose plugin contract."""

    def test_plugin_writes_manifest_and_hooks(self, tmp_path: Path) -> None:
        """A present plugin writes plugin.json and hooks/hooks.json."""
        plugin_dir = tmp_path / "goose-quality-gate"
        result = run_module(
            goose_plugin,
            {
                "path": str(plugin_dir),
                "name": "goose-quality-gate",
                "description": "Run the quality gate.",
                "hooks": [
                    {
                        "event": "SessionEnd",
                        "command": "post-turn-quality-stop-hook",
                        "timeout": 600,
                    }
                ],
            },
        )
        assert result["changed"] is True, "Assertion condition failed"
        manifest = json.loads((plugin_dir / "plugin.json").read_text())
        assert manifest == {
            "name": "goose-quality-gate",
            "version": "1.0.0",
            "description": "Run the quality gate.",
        }, "Assertion condition failed"
        document = json.loads((plugin_dir / "hooks" / "hooks.json").read_text())
        expected_hooks_document = {
            "hooks": {
                "SessionEnd": [
                    {
                        "hooks": [
                            {
                                "type": "command",
                                "command": "post-turn-quality-stop-hook",
                                "timeout": 600,
                            }
                        ]
                    }
                ]
            }
        }
        assert document == expected_hooks_document, "Assertion condition failed"

    def test_plugin_is_idempotent(self, tmp_path: Path) -> None:
        """A second identical run reports no change."""
        plugin_dir = tmp_path / "p"
        args: dict[str, object] = {
            "path": str(plugin_dir),
            "name": "p",
            "hooks": [{"event": "Stop", "command": "gate"}],
        }
        assert run_module(goose_plugin, args)["changed"] is True, (
            "Assertion condition failed"
        )
        assert run_module(goose_plugin, args)["changed"] is False, (
            "Assertion condition failed"
        )

    def test_plugin_groups_hooks_by_matcher(self, tmp_path: Path) -> None:
        """Hooks with matchers are grouped separately from unmatched hooks."""
        plugin_dir = tmp_path / "p"
        run_module(
            goose_plugin,
            {
                "path": str(plugin_dir),
                "name": "p",
                "hooks": [
                    {"event": "PreToolUse", "command": "a", "matcher": "shell"},
                    {"event": "PreToolUse", "command": "b", "matcher": "shell"},
                    {"event": "PreToolUse", "command": "c"},
                ],
            },
        )
        document = json.loads((plugin_dir / "hooks" / "hooks.json").read_text())
        groups = document["hooks"]["PreToolUse"]
        matched = next(g for g in groups if g.get("matcher") == "shell")
        unmatched = next(g for g in groups if "matcher" not in g)
        assert [h["command"] for h in matched["hooks"]] == ["a", "b"], (
            "Assertion condition failed"
        )
        assert [h["command"] for h in unmatched["hooks"]] == ["c"], (
            "Assertion condition failed"
        )

    def test_plugin_absent_removes_directory(self, tmp_path: Path) -> None:
        """Removing a plugin deletes its directory."""
        plugin_dir = tmp_path / "p"
        run_module(
            goose_plugin,
            {
                "path": str(plugin_dir),
                "name": "p",
                "hooks": [{"event": "Stop", "command": "g"}],
            },
        )
        result = run_module(
            goose_plugin, {"path": str(plugin_dir), "name": "p", "state": "absent"}
        )
        assert result["changed"] is True, "Assertion condition failed"
        assert not plugin_dir.exists(), "Assertion condition failed"

    def test_plugin_hook_requires_command(self, tmp_path: Path) -> None:
        """A hook without a command fails."""
        plugin_dir = tmp_path / "p"
        module_test_utils.assert_module_fails(
            typ.cast("_ModuleEntryPoint", goose_plugin),
            {"path": str(plugin_dir), "name": "p", "hooks": [{"event": "Stop"}]},
            "command",
        )
