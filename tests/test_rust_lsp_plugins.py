"""Tests for the helper that finds Claude Code plugins serving Rust.

The role must leave Rust Glancer as the only Rust language server, and Claude
Code starts the first enabled plugin that declares ``.rs``. The helper decides,
from Claude Code's own files, which enabled plugins those are. These tests build
the file layouts Claude Code writes for each way a plugin can declare its server.
"""

from __future__ import annotations

import json
import types
import typing as typ
from pathlib import Path

from rust_lsp_plugins_support import PYTHON, RUST, write_json, write_settings

if typ.TYPE_CHECKING:
    import pytest


def test_installed_plugin_declaring_rust_inline_is_found(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """The built-in directory's layout: servers inline in plugin.json.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    install = tmp_path / "plugins/cache/dir/rust/1"
    write_json(
        install / ".claude-plugin/plugin.json", {"name": "rust", "lspServers": RUST}
    )
    write_json(
        tmp_path / "plugins/installed_plugins.json",
        {"plugins": {"rust@dir": [{"installPath": str(install)}]}},
    )
    settings = write_settings(tmp_path, {"rust@dir": True})

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["serving_rust"] == ["rust@dir"], (
        "a plugin declaring Rust in its installed plugin.json must be found"
    )
    assert report["unidentified"] == [], "nothing about it is unknown"


def test_marketplace_entry_declaring_rust_inline_is_found(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """The official marketplace's layout: servers inline in the marketplace entry.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    market = tmp_path / "plugins/marketplaces/official"
    write_json(
        market / ".claude-plugin/marketplace.json",
        {
            "name": "official",
            "plugins": [
                {"name": "rust", "source": "./plugins/rust", "lspServers": RUST}
            ],
        },
    )
    write_json(
        tmp_path / "plugins/known_marketplaces.json",
        {"official": {"installLocation": str(market)}},
    )
    settings = write_settings(tmp_path, {"rust@official": True})

    assert rust_lsp_plugins.classify(tmp_path, [settings], frozenset())[
        "serving_rust"
    ] == ["rust@official"], (
        "a plugin declaring Rust in its marketplace entry must be found"
    )


def test_directory_marketplace_with_a_lsp_json_file_is_found(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """A directory marketplace named in settings, with the server in .lsp.json.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    market = tmp_path / "elsewhere"
    write_json(
        market / ".claude-plugin/marketplace.json",
        {"name": "mine", "plugins": [{"name": "rust", "source": "./plugins/rust"}]},
    )
    write_json(market / "plugins/rust/.lsp.json", RUST)
    settings = write_settings(
        tmp_path,
        {"rust@mine": True},
        extraKnownMarketplaces={
            "mine": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    assert rust_lsp_plugins.classify(tmp_path, [settings], frozenset())[
        "serving_rust"
    ] == ["rust@mine"], "a plugin declaring Rust in .lsp.json must be found"


def test_extension_match_ignores_case_and_other_languages(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """``.RS`` counts as Rust, and a plugin for another language does not.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    market = tmp_path / "m"
    write_json(
        market / ".claude-plugin/marketplace.json",
        {
            "name": "m",
            "plugins": [
                {
                    "name": "upper",
                    "source": "./u",
                    "lspServers": {"s": {"extensionToLanguage": {".RS": "rust"}}},
                },
                {"name": "py", "source": "./p", "lspServers": PYTHON},
            ],
        },
    )
    (market / "u").mkdir()
    (market / "p").mkdir()
    settings = write_settings(
        tmp_path,
        {"upper@m": True, "py@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["serving_rust"] == ["upper@m"], (
        "an upper-case .RS extension must count as Rust"
    )
    assert report["other"] == ["py@m"], (
        "a plugin for another language must not count as Rust"
    )


def test_a_plugin_with_no_findable_declaration_is_unidentified(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """Nothing on disk means nothing can be said, which is not the same as no.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    settings = write_settings(tmp_path, {"mystery@nowhere": True})

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["mystery@nowhere"], (
        "a plugin with no findable declaration must be unidentified"
    )
    assert report["serving_rust"] == [], (
        "an unidentified plugin must not be reported as serving Rust"
    )


def test_disabled_ignored_and_builtin_plugins_are_not_reported(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """Only enabled, non-ignored, non-built-in plugins are classified.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    settings = write_settings(
        tmp_path,
        {
            "off@x": False,
            "null@x": None,
            "skip@x": True,
            "core@builtin": True,
        },
    )

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset({"skip@x"}))

    assert report == {
        "serving_rust": [],
        "other": [],
        "unidentified": [],
        "problems": {},
    }, "disabled, ignored and built-in plugins must not be reported"


def test_a_later_settings_file_overrides_an_earlier_one(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """Project settings can switch a user-disabled plugin back on.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    user = write_settings(tmp_path, {"mystery@nowhere": False})
    project = write_json(
        tmp_path / "repo/.claude/settings.json",
        {"enabledPlugins": {"mystery@nowhere": True}},
    )

    assert (
        rust_lsp_plugins.classify(tmp_path, [user], frozenset())["unidentified"] == []
    ), "a plugin the user disabled must not be reported"
    assert rust_lsp_plugins.classify(tmp_path, [user, project], frozenset())[
        "unidentified"
    ] == ["mystery@nowhere"], "a project settings file must override the user's"


def test_the_command_prints_one_json_report(
    rust_lsp_plugins: types.ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command line prints the report as a single JSON line and exits 0.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    capsys : pytest.CaptureFixture[str]
        Captures the command's output.
    """
    write_settings(tmp_path, {"mystery@nowhere": True})

    status = rust_lsp_plugins.main(["--config-dir", str(tmp_path)])

    assert status == 0, "the command must exit 0 after printing a report"
    assert json.loads(capsys.readouterr().out) == {
        "other": [],
        "problems": {"mystery@nowhere": rust_lsp_plugins.NO_DECLARATION},
        "serving_rust": [],
        "unidentified": ["mystery@nowhere"],
    }, "the command must print the report as JSON"
