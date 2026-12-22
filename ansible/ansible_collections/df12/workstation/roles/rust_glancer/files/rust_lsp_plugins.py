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
    Enabled plugins whose declarations were all found and read, and do not
    serve Rust.
``problems``
    For each unidentified plugin, why: which file could not be read, or what
    is missing.

A plugin is "other" only when the evidence is complete: its entry was seen and
its own files were read, from the installed copy or from a local marketplace
directory. A plugin from a remote source that is not installed has files nobody
has read, so it is unidentified. A plugin may declare
its language servers in its own manifest, in its marketplace entry, or both (the
official rust-analyzer plugin declares them only in the entry), so a plugin
whose entry cannot be seen is unidentified however its own manifest reads. The
entry is seen in the marketplace's ``marketplace.json`` or in the
``entryDeclarations`` that Claude Code records in ``installed_plugins.json``
when it installs the plugin. A declaration of the wrong shape (servers that
are not an object, a server that is not an object, an ``extensionToLanguage``
that is not an object), a manifest that is present but cannot be read, and
a language server file that is named but missing, also leave the plugin
unidentified; a file that is simply absent is an empty declaration.

A plugin named with ``--ignore`` is reported nowhere: the caller has decided it
needs no identification. A settings file that exists but cannot be read is an
error, because a report built from it would look clean; an absent one is read as
empty. Otherwise the command exits 0, and the caller decides what an
unidentified plugin means.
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
NO_DECLARATION = (
    "no declaration of its language servers was found, or its own files were not read"
)
PLUGIN_MANIFEST = Path(".claude-plugin/plugin.json")
LSP_MANIFEST = Path(".lsp.json")
MARKETPLACE_MANIFEST = Path(".claude-plugin/marketplace.json")
BUILTIN_SUFFIX = "@builtin"


class ManifestError(Exception):
    """A file that should describe a plugin is present but cannot be used."""


def read_object(path: Path, *, required: bool = False) -> dict[str, typ.Any]:
    """Read a JSON object.

    Parameters
    ----------
    path : Path
        The file to read.
    required : bool
        Whether a missing file is an error rather than an empty object.

    Returns
    -------
    dict[str, Any]
        The object; empty when the file is absent and not required.

    Raises
    ------
    ManifestError
        If the file cannot be read, is not JSON, or is not a JSON object.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if required:
            message = f"{path} does not exist"
            raise ManifestError(message) from None
        return {}
    except OSError as error:
        message = f"{path} cannot be read: {error.strerror or error}"
        raise ManifestError(message) from error
    try:
        document = json.loads(text)
    except ValueError as error:
        message = f"{path} is not valid JSON"
        raise ManifestError(message) from error
    if not isinstance(document, dict):
        message = f"{path} is not a JSON object"
        raise ManifestError(message)
    return document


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
        Settings files, lowest precedence first. An absent file enables
        nothing.

    Returns
    -------
    list[str]
        Plugin identifiers that end up enabled, in first-seen order.

    Raises
    ------
    ManifestError
        If a settings file cannot be read or its ``enabledPlugins`` is not an
        object.
    """
    state: dict[str, bool] = {}
    for path in settings_files:
        plugins = read_object(path).get("enabledPlugins")
        if plugins is None:
            continue
        if not isinstance(plugins, dict):
            message = f"{path} has an enabledPlugins that is not an object"
            raise ManifestError(message)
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

    Raises
    ------
    ManifestError
        If the declaration names a file that is missing or unreadable, has no
        directory to resolve a path against, or has a shape other than the
        documented ones: ``lspServers`` that is not an object, a path or a list
        of those, a server that is not an object, or a server whose
        ``extensionToLanguage`` is not an object. Every server is checked, so a
        malformed one is reported even when an earlier one serves ``.rs``.
        An absent declaration (``None``) is an empty one.
    """
    if isinstance(servers, list):
        return any([declares_rust(item, root) for item in servers])  # every item is checked, so a bad one is not skipped
    if isinstance(servers, str):
        if root is None:
            message = f"the language server file {servers!r} has no directory"
            raise ManifestError(message)
        return declares_rust(read_object(root / servers, required=True), root)
    if servers is None:
        return False
    if not isinstance(servers, dict):
        message = f"a language server declaration is a {type(servers).__name__}"
        raise ManifestError(message)
    serves = False
    for name, server in servers.items():
        if not isinstance(server, dict):
            message = f"the language server {name!r} is not an object"
            raise ManifestError(message)
        mapping = server.get("extensionToLanguage")
        if not isinstance(mapping, dict):
            message = f"the language server {name!r} has no extensionToLanguage object"
            raise ManifestError(message)
        serves = serves or any(
            str(extension).lower() == RUST_EXTENSION for extension in mapping
        )
    return serves


def installed_records(config_dir: Path, plugin_id: str) -> list[dict[str, typ.Any]]:
    """List the records Claude Code keeps of one installed plugin.

    Parameters
    ----------
    config_dir : Path
        Claude Code's user configuration directory.
    plugin_id : str
        The ``plugin@marketplace`` identifier.

    Returns
    -------
    list[dict[str, Any]]
        The plugin's entries in ``installed_plugins.json``, possibly none.
    """
    records = read_object(config_dir / "plugins/installed_plugins.json")
    plugins = records.get("plugins")
    entries = plugins.get(plugin_id) if isinstance(plugins, dict) else None
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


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
    # Both are read before either decides, so a malformed one is not skipped.
    in_lsp_file = declares_rust(read_object(plugin_root / LSP_MANIFEST), plugin_root)
    in_manifest = declares_rust(manifest.get("lspServers"), plugin_root)
    return in_lsp_file or in_manifest


def marketplace_entry(root: Path, name: str) -> dict[str, typ.Any] | None:
    """Find a plugin's entry in a marketplace.

    Parameters
    ----------
    root : Path
        The marketplace directory.
    name : str
        The plugin's name within it.

    Returns
    -------
    dict[str, Any] | None
        The entry, or None when the marketplace has none for the plugin.
    """
    listing = read_object(root / MARKETPLACE_MANIFEST).get("plugins")
    for entry in listing if isinstance(listing, list) else []:
        if isinstance(entry, dict) and entry.get("name") == name:
            return entry
    return None


def entry_plugin_root(root: Path, entry: dict[str, typ.Any]) -> Path | None:
    """Find the plugin directory a marketplace entry names, when it is local.

    Parameters
    ----------
    root : Path
        The marketplace directory.
    entry : dict[str, Any]
        The plugin's entry in it.

    Returns
    -------
    Path | None
        The directory the entry's relative ``source`` names, when it exists.
        None for a remote source, or a directory that is not there: the
        plugin's own files cannot be read from the marketplace then.
    """
    source = entry.get("source")
    plugin_root = root / source if isinstance(source, str) else None
    return plugin_root if plugin_root is not None and plugin_root.is_dir() else None


def entry_declares_rust(root: Path, entry: dict[str, typ.Any]) -> bool:
    """Say whether a marketplace entry, or the plugin it names, serves Rust.

    Parameters
    ----------
    root : Path
        The marketplace directory.
    entry : dict[str, Any]
        The plugin's entry in it.

    Returns
    -------
    bool
        True when the entry's own servers or the local plugin directory's serve
        ``.rs``.
    """
    plugin_root = entry_plugin_root(root, entry)
    in_entry = declares_rust(entry.get("lspServers"), plugin_root)
    in_files = plugin_root is not None and plugin_dir_declares_rust(plugin_root)
    return in_entry or in_files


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
        True when a declaration serves ``.rs``. False when every declaration
        was found and none does: the plugin's entry was seen, in the
        marketplace or in Claude Code's record of the install, and the plugin's
        own files were read. None when the entry was not seen, or when the
        plugin's own files were not, however the rest reads.

    Raises
    ------
    ManifestError
        If a declaration is present but cannot be read.
    """
    name, _, marketplace = plugin_id.partition("@")
    entry_seen = False
    files_read = False
    serves = False
    for record in installed_records(config_dir, plugin_id):
        install = record.get("installPath")
        if isinstance(install, str) and Path(install).is_dir():
            files_read = True
            serves = plugin_dir_declares_rust(Path(install)) or serves
        declarations = record.get("entryDeclarations")
        if isinstance(declarations, dict):
            entry_seen = True
            serves = declares_rust(declarations.get("lspServers"), None) or serves
    for root in marketplace_roots(config_dir, settings_files, marketplace):
        entry = marketplace_entry(root, name)
        if entry is not None:
            entry_seen = True
            files_read = files_read or entry_plugin_root(root, entry) is not None
            serves = entry_declares_rust(root, entry) or serves
    if serves:
        return True
    return False if entry_seen and files_read else None


def classify(
    config_dir: Path, settings_files: list[Path], ignore: frozenset[str]
) -> dict[str, typ.Any]:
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
    dict[str, Any]
        The three sorted lists, and ``problems``, which says why each
        unidentified plugin is.

    Raises
    ------
    ManifestError
        If a settings file cannot be read.
    """
    report: dict[str, list[str]] = {
        "serving_rust": [],
        "other": [],
        "unidentified": [],
    }
    problems: dict[str, str] = {}
    for plugin_id in enabled_plugins(settings_files):
        if plugin_id in ignore or plugin_id.endswith(BUILTIN_SUFFIX):
            continue
        try:
            verdict = inspect_plugin(config_dir, settings_files, plugin_id)
        except ManifestError as error:
            verdict, problems[plugin_id] = None, str(error)
        if verdict is None and plugin_id not in problems:
            problems[plugin_id] = NO_DECLARATION
        key = {True: "serving_rust", False: "other", None: "unidentified"}[verdict]
        report[key].append(plugin_id)
    return {**{key: sorted(ids) for key, ids in report.items()}, "problems": problems}


def main(argv: list[str] | None = None) -> int:
    """Run the command line.

    Parameters
    ----------
    argv : list[str] | None
        The arguments, or ``None`` to use ``sys.argv``.

    Returns
    -------
    int
        0 after printing a report; 1 when a settings file cannot be read.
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
    try:
        report = classify(arguments.config_dir, settings, frozenset(arguments.ignore))
    except ManifestError as error:
        sys.stderr.write(f"rust_lsp_plugins: {error}\n")
        return 1
    sys.stdout.write(json.dumps(report, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
