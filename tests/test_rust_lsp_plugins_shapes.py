"""Tests for the helper's strictness about the shape of a declaration.

A declaration that is not of a documented shape says nothing about whether a
plugin serves Rust, so it leaves the plugin unidentified. These tests also hold
the audit to reading only.
"""

from __future__ import annotations

import typing as typ

import pytest
from rust_lsp_plugins_support import (
    PYTHON,
    RUST,
    directory_marketplace,
    install_plugin,
    write_settings,
)

if typ.TYPE_CHECKING:
    import types
    from pathlib import Path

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
    install_plugin(tmp_path, "p@m", manifest, declarations={"strict": True})
    settings = write_settings(tmp_path, {"p@m": True})

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["p@m"], f"{name} must leave it unidentified"
    assert report["other"] == [], f"{name} must not be reported as serving no Rust"
    assert "p@m" in report["problems"], "the report must say why"


def test_a_malformed_entry_declaration_makes_the_plugin_unidentified(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """The marketplace entry's own declaration is checked as strictly.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    settings = directory_marketplace(tmp_path, {"source": "./p", "lspServers": 5})
    (tmp_path / "m/p").mkdir()

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["unidentified"] == ["p@m"], "a bad entry declaration is a problem"


def test_a_well_formed_declaration_for_another_language_is_still_other(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """Strictness about shape must not turn ordinary plugins into problems.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    install_plugin(
        tmp_path, "p@m", {"name": "p", "lspServers": PYTHON}, declarations={}
    )
    settings = write_settings(tmp_path, {"p@m": True})

    report = rust_lsp_plugins.classify(tmp_path, [settings], frozenset())

    assert report["other"] == ["p@m"], "a valid Python server is other"


def test_classify_changes_nothing_under_the_configuration_directory(
    rust_lsp_plugins: types.ModuleType, tmp_path: Path
) -> None:
    """The audit only reads: every file is byte-identical afterwards.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch directory.
    """
    install_plugin(
        tmp_path, "p@m", {"name": "p", "lspServers": PYTHON}, declarations={}
    )
    install_plugin(tmp_path, "q@m", {"name": "q", "lspServers": 5})
    install_plugin(tmp_path, "r@m", {"name": "r", "lspServers": RUST}, declarations={})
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
