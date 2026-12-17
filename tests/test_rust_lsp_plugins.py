"""Tests for the helper that finds Claude Code plugins serving Rust.

The role must leave Rust Glancer as the only Rust language server, and Claude
Code starts the first enabled plugin that declares ``.rs``. The helper decides,
from Claude Code's own files, which enabled plugins those are. These tests build
the file layouts Claude Code writes for each way a plugin can declare its server.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

HELPER = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/rust_glancer"
    / "files/rust_lsp_plugins.py"
)
RUST = {"srv": {"command": "srv", "extensionToLanguage": {".rs": "rust"}}}
PYTHON = {"srv": {"command": "srv", "extensionToLanguage": {".py": "python"}}}


@pytest.fixture(scope="module")
def helper() -> types.ModuleType:
    """Load the helper as a module, since role files are not a package."""
    spec = importlib.util.spec_from_file_location("rust_lsp_plugins", HELPER)
    assert spec is not None, "the helper's import spec must be found"
    assert spec.loader is not None, "the helper's import spec must have a loader"
    module = importlib.util.module_from_spec(spec)
    # A bytecode cache would land inside the role directory, which is shipped.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def _write(path: Path, document: object) -> Path:
    """Write *document* as JSON, creating parents, and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _settings(config: Path, plugins: dict[str, object], **extra: object) -> Path:
    """Write a settings file enabling *plugins*."""
    return _write(config / "settings.json", {"enabledPlugins": plugins, **extra})


def test_installed_plugin_declaring_rust_inline_is_found(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """The built-in directory's layout: servers inline in plugin.json."""
    install = tmp_path / "plugins/cache/dir/rust/1"
    _write(install / ".claude-plugin/plugin.json", {"name": "rust", "lspServers": RUST})
    _write(
        tmp_path / "plugins/installed_plugins.json",
        {"plugins": {"rust@dir": [{"installPath": str(install)}]}},
    )
    settings = _settings(tmp_path, {"rust@dir": True})

    report = helper.classify(tmp_path, [settings], frozenset())

    assert report == {"serving_rust": ["rust@dir"], "other": [], "unidentified": []}, (
        "a plugin declaring Rust in its installed plugin.json must be found"
    )


def test_marketplace_entry_declaring_rust_inline_is_found(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """The official marketplace's layout: servers inline in the marketplace entry."""
    market = tmp_path / "plugins/marketplaces/official"
    _write(
        market / ".claude-plugin/marketplace.json",
        {
            "name": "official",
            "plugins": [
                {"name": "rust", "source": "./plugins/rust", "lspServers": RUST}
            ],
        },
    )
    _write(
        tmp_path / "plugins/known_marketplaces.json",
        {"official": {"installLocation": str(market)}},
    )
    settings = _settings(tmp_path, {"rust@official": True})

    assert helper.classify(tmp_path, [settings], frozenset())["serving_rust"] == [
        "rust@official"
    ], "a plugin declaring Rust in its marketplace entry must be found"


def test_directory_marketplace_with_a_lsp_json_file_is_found(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """A directory marketplace named in settings, with the server in .lsp.json."""
    market = tmp_path / "elsewhere"
    _write(
        market / ".claude-plugin/marketplace.json",
        {"name": "mine", "plugins": [{"name": "rust", "source": "./plugins/rust"}]},
    )
    _write(market / "plugins/rust/.lsp.json", RUST)
    settings = _settings(
        tmp_path,
        {"rust@mine": True},
        extraKnownMarketplaces={
            "mine": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    assert helper.classify(tmp_path, [settings], frozenset())["serving_rust"] == [
        "rust@mine"
    ], "a plugin declaring Rust in .lsp.json must be found"


def test_extension_match_ignores_case_and_other_languages(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """``.RS`` counts as Rust, and a plugin for another language does not."""
    market = tmp_path / "m"
    _write(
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
    settings = _settings(
        tmp_path,
        {"upper@m": True, "py@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    report = helper.classify(tmp_path, [settings], frozenset())

    assert report["serving_rust"] == ["upper@m"], (
        "an upper-case .RS extension must count as Rust"
    )
    assert report["other"] == ["py@m"], (
        "a plugin for another language must not count as Rust"
    )


def test_a_plugin_with_no_findable_declaration_is_unidentified(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """Nothing on disk means nothing can be said, which is not the same as no."""
    settings = _settings(tmp_path, {"mystery@nowhere": True})

    report = helper.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["mystery@nowhere"], (
        "a plugin with no findable declaration must be unidentified"
    )
    assert report["serving_rust"] == [], (
        "an unidentified plugin must not be reported as serving Rust"
    )


def test_disabled_ignored_and_builtin_plugins_are_not_reported(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """Only enabled, non-ignored, non-built-in plugins are classified."""
    settings = _settings(
        tmp_path,
        {
            "off@x": False,
            "null@x": None,
            "skip@x": True,
            "core@builtin": True,
        },
    )

    report = helper.classify(tmp_path, [settings], frozenset({"skip@x"}))

    assert report == {"serving_rust": [], "other": [], "unidentified": []}, (
        "disabled, ignored and built-in plugins must not be reported"
    )


def test_a_later_settings_file_overrides_an_earlier_one(
    helper: types.ModuleType, tmp_path: Path
) -> None:
    """Project settings can switch a user-disabled plugin back on."""
    user = _settings(tmp_path, {"mystery@nowhere": False})
    project = _write(
        tmp_path / "repo/.claude/settings.json",
        {"enabledPlugins": {"mystery@nowhere": True}},
    )

    assert helper.classify(tmp_path, [user], frozenset())["unidentified"] == [], (
        "a plugin the user disabled must not be reported"
    )
    assert helper.classify(tmp_path, [user, project], frozenset())["unidentified"] == [
        "mystery@nowhere"
    ], "a project settings file must override the user's"


@pytest.mark.parametrize("content", ["", "not json", "[1, 2]", '{"enabledPlugins": 3}'])
def test_unreadable_settings_enable_nothing(
    helper: types.ModuleType, tmp_path: Path, content: str
) -> None:
    """A malformed settings file yields an empty report, never a crash."""
    path = tmp_path / "settings.json"
    path.write_text(content, encoding="utf-8")

    assert helper.classify(tmp_path, [path], frozenset()) == {
        "serving_rust": [],
        "other": [],
        "unidentified": [],
    }, "malformed settings must enable nothing"


def test_the_command_prints_one_json_report(
    helper: types.ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command line prints the report as a single JSON line and exits 0."""
    _settings(tmp_path, {"mystery@nowhere": True})

    status = helper.main(["--config-dir", str(tmp_path)])

    assert status == 0, "the command must exit 0 after printing a report"
    assert json.loads(capsys.readouterr().out) == {
        "other": [],
        "serving_rust": [],
        "unidentified": ["mystery@nowhere"],
    }, "the command must print the report as JSON"
