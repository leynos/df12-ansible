"""A Rust server in one declaration must not hide a malformed one beside it.

The helper joins two declarations in two places: a plugin directory's
``.lsp.json`` with its manifest's ``lspServers``, and a marketplace entry's
servers with the plugin directory it names. Both sides of each pair are read,
so a malformed one is reported whichever side serves ``.rs``.
"""

from __future__ import annotations

import typing as typ

import pytest
from rust_lsp_plugins_support import RUST, write_json, write_settings

if typ.TYPE_CHECKING:
    import types
    from pathlib import Path

MALFORMED: typ.Final = {"srv": "not-an-object"}
ORDERS: typ.Final = pytest.mark.parametrize(
    ("first", "second"),
    [(RUST, MALFORMED), (MALFORMED, RUST)],
    ids=["rust-then-malformed", "malformed-then-rust"],
)


def _assert_unidentified(report: dict[str, typ.Any]) -> None:
    """Require the plugin to be unidentified, with the reason given."""
    assert report["unidentified"] == ["p@m"], "a malformed declaration is not skipped"
    assert report["serving_rust"] == [], "the other declaration must not decide"
    assert "srv" in report["problems"]["p@m"], "the report must say why"


@ORDERS
def test_both_files_of_a_plugin_directory_are_checked(
    rust_lsp_plugins: types.ModuleType,
    tmp_path: Path,
    first: dict[str, object],
    second: dict[str, object],
) -> None:
    """``.lsp.json`` (read first) and the manifest's ``lspServers`` both count.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch configuration directory.
    first : dict[str, object]
        The servers in ``.lsp.json``.
    second : dict[str, object]
        The servers in the plugin manifest.
    """
    install = tmp_path / "plugins/cache/m/p/1.0.0"
    write_json(install / ".lsp.json", first)
    write_json(install / ".claude-plugin/plugin.json", {"lspServers": second})
    write_json(
        tmp_path / "plugins/installed_plugins.json",
        {
            "plugins": {
                "p@m": [{"installPath": str(install), "entryDeclarations": {}}]
            }
        },
    )
    settings = write_settings(tmp_path, {"p@m": True})

    _assert_unidentified(
        rust_lsp_plugins.classify(tmp_path, [settings], frozenset())
    )


@ORDERS
def test_a_marketplace_entry_and_its_plugin_directory_are_checked(
    rust_lsp_plugins: types.ModuleType,
    tmp_path: Path,
    first: dict[str, object],
    second: dict[str, object],
) -> None:
    """The entry's servers (read first) and the plugin's own files both count.

    Parameters
    ----------
    rust_lsp_plugins : types.ModuleType
        The helper.
    tmp_path : Path
        A scratch configuration directory.
    first : dict[str, object]
        The servers in the marketplace entry.
    second : dict[str, object]
        The servers in the plugin directory's manifest.
    """
    market = tmp_path / "market"
    entry = {"name": "p", "source": "./p", "lspServers": first}
    write_json(
        market / ".claude-plugin/marketplace.json",
        {"name": "m", "plugins": [entry]},
    )
    write_json(market / "p/.claude-plugin/plugin.json", {"lspServers": second})
    settings = write_settings(
        tmp_path,
        {"p@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )

    _assert_unidentified(
        rust_lsp_plugins.classify(tmp_path, [settings], frozenset())
    )
