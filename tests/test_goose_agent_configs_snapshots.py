"""Snapshot tests for generated goose configuration artefacts."""

import json
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.modules import (
    goose_extension,
    goose_hints,
    goose_plugin,
    goose_recipe,
    goose_skill,
)
from ansible_module_runner import run_module


def _provision_goose_artefacts(home: Path) -> None:
    """Invoke each goose module to generate its configuration artefact."""
    run_module(
        goose_extension,
        {
            "path": str(home / "config.yaml"),
            "name": "firecrawl",
            "type": "stdio",
            "cmd": "firecrawl-mcp",
            "args": ["--stdio"],
            "envs": {"LOG_LEVEL": "info"},
            "timeout": 300,
        },
    )
    run_module(
        goose_hints,
        {
            "path": str(home / ".goosehints"),
            "content": "Read AGENTS.md before making changes.",
        },
    )
    run_module(
        goose_plugin,
        {
            "path": str(home / "plugins" / "goose-quality-gate"),
            "name": "goose-quality-gate",
            "description": "Run the repository quality gate when a session ends.",
            "hooks": [
                {
                    "event": "SessionEnd",
                    "command": "post-turn-quality-stop-hook",
                    "timeout": 600,
                }
            ],
        },
    )
    run_module(
        goose_recipe,
        {
            "path": str(home / "recipes" / "wyvern.yaml"),
            "name": "wyvern",
            "description": "Fast reconnaissance sub-agent.",
            "instructions": "You are wyvern, a fast reconnaissance agent.",
        },
    )
    run_module(
        goose_skill,
        {
            "path": str(home / "skills" / "repo-reviewer"),
            "name": "Repo reviewer",
            "description": "Review repository changes.",
            "body": "Read AGENTS.md before reviewing.",
            "extra_files": {"references/checklist.md": "Check tests and docs.\n"},
        },
    )


def _read_goose_artefacts(home: Path) -> dict[str, str]:
    """Read every generated artefact back into a dict keyed by relative path."""
    plugin_dir = home / "plugins" / "goose-quality-gate"
    return {
        "config.yaml": (home / "config.yaml").read_text(encoding="utf-8"),
        ".goosehints": (home / ".goosehints").read_text(encoding="utf-8"),
        "plugins/goose-quality-gate/plugin.json": json.dumps(
            json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8")),
            indent=2,
            sort_keys=True,
        )
        + "\n",
        "plugins/goose-quality-gate/hooks/hooks.json": json.dumps(
            json.loads(
                (plugin_dir / "hooks" / "hooks.json").read_text(encoding="utf-8")
            ),
            indent=2,
            sort_keys=True,
        )
        + "\n",
        "recipes/wyvern.yaml": (home / "recipes" / "wyvern.yaml").read_text(
            encoding="utf-8"
        ),
        "skills/repo-reviewer/SKILL.md": (
            home / "skills" / "repo-reviewer" / "SKILL.md"
        ).read_text(encoding="utf-8"),
        "skills/repo-reviewer/references/checklist.md": (
            home / "skills" / "repo-reviewer" / "references" / "checklist.md"
        ).read_text(encoding="utf-8"),
    }


def test_goose_generated_configuration_matches_snapshot(
    tmp_path: Path,
    snapshot,
) -> None:
    """Capture the generated goose extension, hints, plugin, recipe, and skill."""
    home = tmp_path / "goose"
    home.mkdir()
    _provision_goose_artefacts(home)
    assert _read_goose_artefacts(home) == snapshot, "Assertion condition failed"
