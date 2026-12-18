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
from rust_lsp_plugins_support import PYTHON, RUST, write_json, write_settings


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
        write_json(install / ".claude-plugin/plugin.json", manifest)
    record: dict[str, object] = {"installPath": str(install)}
    if declarations is not None:
        record["entryDeclarations"] = declarations
    path = config / "plugins/installed_plugins.json"
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    existing.setdefault("plugins", {})[plugin_id] = [record]
    write_json(path, existing)
    return install


def test_an_installed_copy_without_a_declaration_and_no_marketplace_entry_is_unidentified(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """The official plugin declares its server only in the marketplace entry."""
    _install(tmp_path, "later@market", {"name": "later"})
    settings = write_settings(tmp_path, {"later@market": True})

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["later@market"], (
        "a plugin whose marketplace entry is missing might declare Rust there"
    )
    assert report["other"] == [], "it must not be reported as not serving Rust"


def test_a_recorded_entry_that_declares_nothing_lets_an_installed_copy_be_other(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """Claude Code's own record of the entry stands in for a missing marketplace."""
    _install(tmp_path, "tool@dir", {"name": "tool"}, declarations={"strict": True})
    settings = write_settings(tmp_path, {"tool@dir": True})

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["other"] == ["tool@dir"], (
        "the entry is known, declares no server and the copy declares none"
    )


def test_a_recorded_entry_declaring_rust_is_found_without_the_marketplace(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """The entry's declarations are kept in installed_plugins.json."""
    _install(
        tmp_path, "later@market", {"name": "later"}, declarations={"lspServers": RUST}
    )
    settings = write_settings(tmp_path, {"later@market": True})

    assert rust_lsp_plugins.classify(tmp_path, [settings], frozenset())[
        "serving_rust"
    ] == ["later@market"], "a Rust server declared by the recorded entry must be found"


def test_other_language_servers_in_the_copy_do_not_settle_a_missing_entry(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """A copy declaring Python servers says nothing about the entry's Rust ones."""
    _install(tmp_path, "mixed@market", {"name": "mixed", "lspServers": PYTHON})
    settings = write_settings(tmp_path, {"mixed@market": True})

    assert rust_lsp_plugins.classify(tmp_path, [settings], frozenset())[
        "unidentified"
    ] == ["mixed@market"], (
        "without the entry, the copy's other-language servers are not the whole story"
    )


@pytest.mark.parametrize(
    "damage",
    ["plugin_json", "lsp_json", "marketplace_json", "missing_server_file"],
)
def test_an_unreadable_declaration_makes_the_plugin_unidentified(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path, damage: str
) -> None:
    """A manifest that cannot be read is not evidence that a plugin serves no Rust."""
    market = tmp_path / "m"
    entry: dict[str, object] = {"name": "p", "source": "./p"}
    if damage == "missing_server_file":
        entry["lspServers"] = "./servers.json"
    write_json(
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
    settings = write_settings(
        tmp_path,
        {"p@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["p@m"], (
        f"{damage} must leave the plugin unidentified"
    )
    assert "p@m" in report["problems"], "the report must say why"


def test_an_absent_optional_file_is_not_a_problem(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """A plugin with no .lsp.json and a known entry is simply not a Rust server."""
    market = tmp_path / "m"
    write_json(
        market / ".claude-plugin/marketplace.json",
        {"name": "m", "plugins": [{"name": "p", "source": "./p"}]},
    )
    (market / "p").mkdir()
    settings = write_settings(
        tmp_path,
        {"p@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    assert rust_lsp_plugins.classify(tmp_path, [settings], frozenset())["other"] == [
        "p@m"
    ], "absent files are fine"


@pytest.mark.parametrize("content", ["", "not json", "[1, 2]", '{"enabledPlugins": 3}'])
def test_the_command_rejects_malformed_user_settings(
    rust_lsp_plugins: types.ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    content: str,
) -> None:
    """A clean audit must never come from settings that could not be read."""
    path = tmp_path / "settings.json"
    path.write_text(content, encoding="utf-8")

    status = rust_lsp_plugins.main([
        "--config-dir",
        str(tmp_path),
        "--settings",
        str(path),
    ])

    captured = capsys.readouterr()
    assert status != 0, "malformed settings must fail the command"
    assert str(path) in captured.err, "the error must name the file"
    assert not captured.out, "no report may be printed"


def test_the_command_treats_absent_settings_as_empty(
    rust_lsp_plugins: types.ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A repository without a settings file enables nothing."""
    status = rust_lsp_plugins.main([
        "--config-dir",
        str(tmp_path),
        "--settings",
        str(tmp_path / "absent.json"),
    ])

    assert status == 0, "an absent settings file is not an error"
    assert json.loads(capsys.readouterr().out)["serving_rust"] == [], (
        "an absent settings file enables nothing"
    )


def _directory_marketplace(tmp_path: Path, entry: dict[str, object]) -> Path:
    """Declare a directory marketplace ``m`` holding *entry* and enable ``p@m``."""
    market = tmp_path / "m"
    write_json(
        market / ".claude-plugin/marketplace.json",
        {"name": "m", "plugins": [{"name": "p", **entry}]},
    )
    return write_settings(
        tmp_path,
        {"p@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )


@pytest.mark.parametrize(
    "entry",
    [
        {"source": {"source": "github", "repo": "someone/plugin"}},
        {"source": "./missing"},
        {"source": {"source": "url", "url": "https://example.invalid/p.git"}},
        {},
    ],
    ids=["remote-object-source", "absent-local-directory", "remote-url", "no-source"],
)
def test_an_entry_whose_plugin_files_were_never_read_is_unidentified(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path, entry: dict[str, object]
) -> None:
    """The entry alone does not say what the plugin's own files declare."""
    settings = _directory_marketplace(tmp_path, entry)

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["p@m"], (
        "a plugin whose own files were not read must be unidentified"
    )
    assert report["other"] == [], "it must not be reported as serving no Rust"
    assert "p@m" in report["problems"], "the report must say why"


def test_a_recorded_entry_without_a_readable_copy_is_unidentified(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """Claude Code's record of the entry is not the plugin's own files."""
    write_json(
        tmp_path / "plugins/installed_plugins.json",
        {
            "plugins": {
                "p@m": [
                    {
                        "installPath": str(tmp_path / "gone"),
                        "entryDeclarations": {"lspServers": PYTHON},
                    }
                ]
            }
        },
    )
    settings = write_settings(tmp_path, {"p@m": True})

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["p@m"], (
        "a missing copy must leave it unidentified"
    )


def test_an_entry_with_a_read_local_directory_declaring_nothing_is_other(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """Every declaration was read, and none serves Rust."""
    settings = _directory_marketplace(tmp_path, {"source": "./p"})
    (tmp_path / "m/p").mkdir()

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["other"] == ["p@m"], "a fully read plugin with no Rust is other"


MALFORMED_DECLARATIONS = {
    "lspServers-number": {"lspServers": 5},
    "lspServers-bool": {"lspServers": True},
    "server-entry-string": {"lspServers": {"srv": "rust-analyzer"}},
    "server-entry-list": {"lspServers": {"srv": []}},
    "extensionToLanguage-list": {
        "lspServers": {"srv": {"command": "srv", "extensionToLanguage": [".rs"]}}
    },
    "extensionToLanguage-string": {
        "lspServers": {"srv": {"command": "srv", "extensionToLanguage": ".rs"}}
    },
    "extensionToLanguage-missing": {"lspServers": {"srv": {"command": "srv"}}},
    "list-item-number": {"lspServers": [RUST, 7]},
}


@pytest.mark.parametrize("name", sorted(MALFORMED_DECLARATIONS))
def test_a_malformed_declaration_makes_the_plugin_unidentified(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path, name: str
) -> None:
    """A declaration of the wrong shape is not evidence that a plugin serves no Rust.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch configuration directory.
    name : str
        Which malformed shape to plant in the installed ``plugin.json``.
    """
    manifest: dict[str, object] = {"name": "p", **MALFORMED_DECLARATIONS[name]}
    _install(tmp_path, "p@m", manifest, declarations={"strict": True})
    settings = write_settings(tmp_path, {"p@m": True})

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["p@m"], f"{name} must leave it unidentified"
    assert report["other"] == [], f"{name} must not be reported as serving no Rust"
    assert "p@m" in report["problems"], "the report must say why"


def test_a_malformed_entry_declaration_makes_the_plugin_unidentified(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """The marketplace entry's own declaration is checked as strictly."""
    market = tmp_path / "m"
    write_json(
        market / ".claude-plugin/marketplace.json",
        {"name": "m", "plugins": [{"name": "p", "source": "./p", "lspServers": 5}]},
    )
    (market / "p").mkdir()
    settings = write_settings(
        tmp_path,
        {"p@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["p@m"], "a bad entry declaration is a problem"


def test_a_well_formed_declaration_for_another_language_is_still_other(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """Strictness about shape must not turn ordinary plugins into problems."""
    _install(tmp_path, "p@m", {"name": "p", "lspServers": PYTHON}, declarations={})
    settings = write_settings(tmp_path, {"p@m": True})

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["other"] == ["p@m"], "a valid Python server is other"


def test_classify_changes_nothing_under_the_configuration_directory(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """The audit only reads: every file is byte-identical afterwards."""
    _install(tmp_path, "p@m", {"name": "p", "lspServers": PYTHON}, declarations={})
    _install(tmp_path, "q@m", {"name": "q", "lspServers": 5})
    _install(tmp_path, "r@m", {"name": "r", "lspServers": RUST}, declarations={})
    settings = write_settings(tmp_path, {"p@m": True, "q@m": True, "r@m": True})

    def snapshot() -> dict[str, bytes | None]:
        """Read every path under the directory; directories map to None."""
        return {
            str(path.relative_to(tmp_path)): path.read_bytes()
            if path.is_file()
            else None
            for path in sorted(tmp_path.rglob("*"))
        }

    before = snapshot()

    rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert snapshot() == before, "classify must not create, change or remove a file"
