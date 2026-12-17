"""Tests for the helper's strict identification of Claude Code plugins.

A plugin is "other" only when every declaration of its language servers was
found and read. These tests cover the cases that must leave a plugin
unidentified, and the command's handling of settings it cannot read.
"""

from __future__ import annotations

import json
import types
from pathlib import Path

import pytest
from test_rust_lsp_plugins import PYTHON, RUST, _settings, _write, helper

__all__ = ["helper"]


def _install(
    config: Path,
    plugin_id: str,
    manifest: dict[str, object] | None,
    declarations: dict[str, object] | None = None,
) -> Path:
    """Record an installed plugin the way Claude Code does, and return its copy."""
    name, _, marketplace = plugin_id.partition("@")
    install = config / "plugins/cache" / marketplace / name / "1.0.0"
    install.mkdir(parents=True)
    if manifest is not None:
        _write(install / ".claude-plugin/plugin.json", manifest)
    record: dict[str, object] = {"installPath": str(install)}
    if declarations is not None:
        record["entryDeclarations"] = declarations
    path = config / "plugins/installed_plugins.json"
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    existing.setdefault("plugins", {})[plugin_id] = [record]
    _write(path, existing)
    return install


def test_an_installed_copy_without_a_declaration_and_no_marketplace_entry_is_unidentified(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """The official plugin declares its server only in the marketplace entry."""
    _install(tmp_path, "later@market", {"name": "later"})
    settings = _settings(tmp_path, {"later@market": True})

    report = helper.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["later@market"], (
        "a plugin whose marketplace entry is missing might declare Rust there"
    )
    assert report["other"] == [], "it must not be reported as not serving Rust"


def test_a_recorded_entry_that_declares_nothing_lets_an_installed_copy_be_other(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """Claude Code's own record of the entry stands in for a missing marketplace."""
    _install(tmp_path, "tool@dir", {"name": "tool"}, declarations={"strict": True})
    settings = _settings(tmp_path, {"tool@dir": True})

    report = helper.classify(tmp_path, [settings], frozenset())

    assert report["other"] == ["tool@dir"], (
        "the entry is known, declares no server and the copy declares none"
    )


def test_a_recorded_entry_declaring_rust_is_found_without_the_marketplace(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """The entry's declarations are kept in installed_plugins.json."""
    _install(
        tmp_path, "later@market", {"name": "later"}, declarations={"lspServers": RUST}
    )
    settings = _settings(tmp_path, {"later@market": True})

    assert helper.classify(tmp_path, [settings], frozenset())["serving_rust"] == [
        "later@market"
    ], "a Rust server declared by the recorded entry must be found"


def test_other_language_servers_in_the_copy_do_not_settle_a_missing_entry(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """A copy declaring Python servers says nothing about the entry's Rust ones."""
    _install(tmp_path, "mixed@market", {"name": "mixed", "lspServers": PYTHON})
    settings = _settings(tmp_path, {"mixed@market": True})

    assert helper.classify(tmp_path, [settings], frozenset())["unidentified"] == [
        "mixed@market"
    ], "without the entry, the copy's other-language servers are not the whole story"


@pytest.mark.parametrize(
    "damage",
    ["plugin_json", "lsp_json", "marketplace_json", "missing_server_file"],
)
def test_an_unreadable_declaration_makes_the_plugin_unidentified(
    helper: types.ModuleType, tmp_path: Path, damage: str
) -> None:
    """A manifest that cannot be read is not evidence that a plugin serves no Rust."""
    market = tmp_path / "m"
    entry: dict[str, object] = {"name": "p", "source": "./p"}
    if damage == "missing_server_file":
        entry["lspServers"] = "./servers.json"
    _write(
        market / ".claude-plugin/marketplace.json",
        {"name": "m", "plugins": [entry]},
    )
    if damage == "marketplace_json":
        (market / ".claude-plugin/marketplace.json").write_text("{", encoding="utf-8")
    (market / "p/.claude-plugin").mkdir(parents=True)
    (market / "p/.claude-plugin/plugin.json").write_text(
        "{" if damage == "plugin_json" else "{}", encoding="utf-8"
    )
    if damage == "lsp_json":
        (market / "p/.lsp.json").write_text("not json", encoding="utf-8")
    settings = _settings(
        tmp_path,
        {"p@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    report = helper.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["p@m"], (
        f"{damage} must leave the plugin unidentified"
    )
    assert "p@m" in report["problems"], "the report must say why"


def test_an_absent_optional_file_is_not_a_problem(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """A plugin with no .lsp.json and a known entry is simply not a Rust server."""
    market = tmp_path / "m"
    _write(
        market / ".claude-plugin/marketplace.json",
        {"name": "m", "plugins": [{"name": "p", "source": "./p"}]},
    )
    (market / "p").mkdir()
    settings = _settings(
        tmp_path,
        {"p@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    assert helper.classify(tmp_path, [settings], frozenset())["other"] == ["p@m"], (
        "absent files are fine"
    )


@pytest.mark.parametrize("content", ["", "not json", "[1, 2]", '{"enabledPlugins": 3}'])
def test_the_command_rejects_malformed_user_settings(
    helper: types.ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    content: str,
) -> None:
    """A clean audit must never come from settings that could not be read."""
    path = tmp_path / "settings.json"
    path.write_text(content, encoding="utf-8")

    status = helper.main(["--config-dir", str(tmp_path), "--settings", str(path)])

    captured = capsys.readouterr()
    assert status != 0, "malformed settings must fail the command"
    assert str(path) in captured.err, "the error must name the file"
    assert not captured.out, "no report may be printed"


def test_the_command_treats_absent_settings_as_empty(
    helper: types.ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A repository without a settings file enables nothing."""
    status = helper.main([
        "--config-dir",
        str(tmp_path),
        "--settings",
        str(tmp_path / "absent.json"),
    ])

    assert status == 0, "an absent settings file is not an error"
    assert json.loads(capsys.readouterr().out)["serving_rust"] == [], (
        "an absent settings file enables nothing"
    )
