#!/usr/bin/env python3
"""Find the Claude Code plugins that would serve Rust source files.

Claude Code starts one language server per file extension, and the first
enabled plugin that declares ``.rs`` wins. Replacing rust-analyzer with Rust
Glancer therefore means disabling every enabled plugin that could serve Rust,
whatever marketplace it came from, not only the one plugin identifier the
official marketplace uses.

The command reads the user's Claude Code state without changing it. For each
enabled plugin in the given settings files it looks for the plugin's language
server declarations in two places: the installed copy that
``plugins/installed_plugins.json`` points at (``.claude-plugin/plugin.json``
or ``.lsp.json``), and the marketplace entry the plugin came from (the
marketplace's ``.claude-plugin/marketplace.json``). It prints one JSON object:

``serving_rust``
    Enabled plugins that declare a server for ``.rs``.
``unidentified``
    Enabled plugins whose declarations could not be found anywhere, so nothing
    can be said about whether they serve Rust.
``other``
    Enabled plugins that were identified and do not serve Rust.

A plugin named with ``--ignore`` is reported nowhere: the caller has decided it
needs no identification. The command exits 0 whenever it could read its inputs,
so the caller decides what an unidentified plugin means.
"""

from __future__ import annotations

import argparse
import json
import sys
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

RUST_EXTENSION = ".rs"
PLUGIN_MANIFEST = Path(".claude-plugin/plugin.json")
LSP_MANIFEST = Path(".lsp.json")
MARKETPLACE_MANIFEST = Path(".claude-plugin/marketplace.json")
BUILTIN_SUFFIX = "@builtin"


def read_object(path: Path) -> dict[str, typ.Any]:
    """Read a JSON object, treating a missing or malformed file as empty.

    Parameters
    ----------
    path : Path
        The file to read.

    Returns
    -------
    dict[str, Any]
        The object, or an empty mapping when the file is absent, unreadable or
        not a JSON object.
    """
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def is_enabled(value: object) -> bool:
    """Say whether an ``enabledPlugins`` value switches a plugin on.

    Parameters
    ----------
    value : object
        The raw value from a settings file.

    Returns
    -------
    bool
        False for ``false`` and ``null``; true for anything else.
    """
    return value is not None and value is not False


def enabled_plugins(settings_files: cabc.Iterable[Path]) -> list[str]:
    """List the plugins any of the settings files enables.

    A later file overrides an earlier one, as Claude Code's scopes do.

    Parameters
    ----------
    settings_files : Iterable[Path]
        Settings files, lowest precedence first.

    Returns
    -------
    list[str]
        Plugin identifiers that end up enabled, in first-seen order.
    """
    state: dict[str, bool] = {}
    for path in settings_files:
        plugins = read_object(path).get("enabledPlugins")
        if isinstance(plugins, dict):
            for plugin_id, value in plugins.items():
                state[plugin_id] = is_enabled(value)
    return [plugin_id for plugin_id, on in state.items() if on]


def declares_rust(servers: object, root: Path | None) -> bool:
    """Say whether a ``lspServers`` declaration serves ``.rs``.

    Parameters
    ----------
    servers : object
        The declaration: a mapping of servers, a path to a JSON file holding
        one, or a list of those.
    root : Path | None
        The directory relative paths are resolved against, if any.

    Returns
    -------
    bool
        True when any server maps ``.rs`` to a language.
    """
    if isinstance(servers, list):
        return any(declares_rust(item, root) for item in servers)
    if isinstance(servers, str):
        if root is None:
            return False
        return declares_rust(read_object(root / servers), root)
    if not isinstance(servers, dict):
        return False
    for server in servers.values():
        mapping = (
            server.get("extensionToLanguage") if isinstance(server, dict) else None
        )
        if isinstance(mapping, dict) and any(
            str(extension).lower() == RUST_EXTENSION for extension in mapping
        ):
            return True
    return False


def installed_roots(config_dir: Path, plugin_id: str) -> list[Path]:
    """List the directories Claude Code has installed a plugin into.

    Parameters
    ----------
    config_dir : Path
        Claude Code's user configuration directory.
    plugin_id : str
        The ``plugin@marketplace`` identifier.

    Returns
    -------
    list[Path]
        The existing install directories, possibly none.
    """
    records = read_object(config_dir / "plugins/installed_plugins.json")
    plugins = records.get("plugins")
    entries = plugins.get(plugin_id) if isinstance(plugins, dict) else None
    roots = []
    for entry in entries if isinstance(entries, list) else []:
        install_path = entry.get("installPath") if isinstance(entry, dict) else None
        if isinstance(install_path, str) and Path(install_path).is_dir():
            roots.append(Path(install_path))
    return roots


def marketplace_roots(
    config_dir: Path, settings_files: cabc.Iterable[Path], marketplace: str
) -> list[Path]:
    """List the directories a marketplace is available from.

    Parameters
    ----------
    config_dir : Path
        Claude Code's user configuration directory.
    settings_files : Iterable[Path]
        Settings files that may declare the marketplace by directory.
    marketplace : str
        The marketplace name.

    Returns
    -------
    list[Path]
        The existing marketplace directories, possibly none.
    """
    candidates: list[object] = []
    known = read_object(config_dir / "plugins/known_marketplaces.json")
    record = known.get(marketplace)
    if isinstance(record, dict):
        candidates.append(record.get("installLocation"))
    for path in settings_files:
        declared = read_object(path).get("extraKnownMarketplaces")
        entry = declared.get(marketplace) if isinstance(declared, dict) else None
        source = entry.get("source") if isinstance(entry, dict) else None
        if isinstance(source, dict) and source.get("source") == "directory":
            candidates.append(source.get("path"))
    candidates.append(config_dir / "plugins/marketplaces" / marketplace)
    return [Path(str(c)) for c in candidates if c and Path(str(c)).is_dir()]


def plugin_dir_declares_rust(plugin_root: Path) -> bool:
    """Say whether a plugin directory's own files declare a Rust server.

    Parameters
    ----------
    plugin_root : Path
        The plugin's directory.

    Returns
    -------
    bool
        True when its ``.lsp.json`` or its ``plugin.json`` serves ``.rs``.
    """
    manifest = read_object(plugin_root / PLUGIN_MANIFEST)
    return declares_rust(read_object(plugin_root / LSP_MANIFEST), plugin_root) or (
        declares_rust(manifest.get("lspServers"), plugin_root)
    )


def marketplace_entry_verdict(root: Path, name: str) -> bool | None:
    """Decide whether a marketplace's entry for a plugin serves Rust.

    Parameters
    ----------
    root : Path
        The marketplace directory.
    name : str
        The plugin's name within it.

    Returns
    -------
    bool | None
        True when the entry or the plugin directory it names serves ``.rs``,
        False when the entry exists and does not, None when there is no entry.
    """
    listing = read_object(root / MARKETPLACE_MANIFEST).get("plugins")
    for entry in listing if isinstance(listing, list) else []:
        if not isinstance(entry, dict) or entry.get("name") != name:
            continue
        source = entry.get("source")
        plugin_root = root / source if isinstance(source, str) else None
        return declares_rust(entry.get("lspServers"), plugin_root) or (
            plugin_root is not None and plugin_dir_declares_rust(plugin_root)
        )
    return None


def inspect_plugin(
    config_dir: Path, settings_files: list[Path], plugin_id: str
) -> bool | None:
    """Decide whether one plugin serves Rust.

    Parameters
    ----------
    config_dir : Path
        Claude Code's user configuration directory.
    settings_files : list[Path]
        The settings files in play.
    plugin_id : str
        The ``plugin@marketplace`` identifier.

    Returns
    -------
    bool | None
        True when it serves ``.rs``, False when its declarations were found
        and do not, None when no declaration could be found at all.
    """
    name, _, marketplace = plugin_id.partition("@")
    verdicts = [
        plugin_dir_declares_rust(root)
        for root in installed_roots(config_dir, plugin_id)
    ]
    for root in marketplace_roots(config_dir, settings_files, marketplace):
        verdict = marketplace_entry_verdict(root, name)
        if verdict is not None:
            verdicts.append(verdict)
    if not verdicts:
        return None
    return any(verdicts)


def classify(
    config_dir: Path, settings_files: list[Path], ignore: frozenset[str]
) -> dict[str, list[str]]:
    """Sort every enabled plugin into serving Rust, other or unidentified.

    Parameters
    ----------
    config_dir : Path
        Claude Code's user configuration directory.
    settings_files : list[Path]
        The settings files in play, lowest precedence first.
    ignore : frozenset[str]
        Plugin identifiers to leave out of the report.

    Returns
    -------
    dict[str, list[str]]
        The three lists, each sorted.
    """
    report: dict[str, list[str]] = {
        "serving_rust": [],
        "other": [],
        "unidentified": [],
    }
    for plugin_id in enabled_plugins(settings_files):
        if plugin_id in ignore or plugin_id.endswith(BUILTIN_SUFFIX):
            continue
        verdict = inspect_plugin(config_dir, settings_files, plugin_id)
        key = {True: "serving_rust", False: "other", None: "unidentified"}[verdict]
        report[key].append(plugin_id)
    return {key: sorted(ids) for key, ids in report.items()}


def main(argv: list[str] | None = None) -> int:
    """Run the command line.

    Parameters
    ----------
    argv : list[str] | None
        The arguments, or ``None`` to use ``sys.argv``.

    Returns
    -------
    int
        The exit status: 0 after printing a report.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config-dir", required=True, type=Path)
    parser.add_argument(
        "--settings",
        action="append",
        default=[],
        type=Path,
        help="a settings file, lowest precedence first; repeatable",
    )
    parser.add_argument("--ignore", action="append", default=[])
    arguments = parser.parse_args(argv)
    settings = arguments.settings or [arguments.config_dir / "settings.json"]
    report = classify(arguments.config_dir, settings, frozenset(arguments.ignore))
    sys.stdout.write(json.dumps(report, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
