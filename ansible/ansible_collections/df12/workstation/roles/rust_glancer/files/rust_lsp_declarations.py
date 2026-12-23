"""Read the language server declarations Claude Code keeps for a plugin.

``rust_lsp_plugins.py`` imports this module from its own directory, so the two
files travel together. Everything here only reads.
"""

from __future__ import annotations

import itertools
import json
import stat
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

RUST_EXTENSION = ".rs"
PLUGIN_MANIFEST = Path(".claude-plugin/plugin.json")
LSP_MANIFEST = Path(".lsp.json")
MARKETPLACE_MANIFEST = Path(".claude-plugin/marketplace.json")
PROJECT_SCOPES = frozenset({"project", "local"})


class ManifestError(Exception):
    """A file that should describe a plugin is present but cannot be used."""


def _read_text(path: Path, *, required: bool) -> str | None:
    """Read a file.

    Returns
    -------
    str | None
        The text, or None when the file is absent and not required.

    Raises
    ------
    ManifestError
        If the file cannot be read, or is absent and required.
    """
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if not required:
            return None
        message = f"{path} does not exist"
        raise ManifestError(message) from None
    except OSError as error:
        message = f"{path} cannot be read: {error.strerror or error}"
        raise ManifestError(message) from error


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
    text = _read_text(path, required=required)
    if text is None:
        return {}
    try:
        document = json.loads(text)
    except ValueError as error:
        message = f"{path} is not valid JSON"
        raise ManifestError(message) from error
    if not isinstance(document, dict):
        message = f"{path} is not a JSON object"
        raise ManifestError(message)
    return document


def _server_serves_rust(name: str, server: object) -> bool:
    """Say whether one server maps ``.rs`` to a language.

    Returns
    -------
    bool
        True when it does.

    Raises
    ------
    ManifestError
        If the server or its ``extensionToLanguage`` is not an object.
    """
    if not isinstance(server, dict):
        message = f"the language server {name!r} is not an object"
        raise ManifestError(message)
    mapping = server.get("extensionToLanguage")
    if not isinstance(mapping, dict):
        message = f"the language server {name!r} has no extensionToLanguage object"
        raise ManifestError(message)
    return any(str(extension).lower() == RUST_EXTENSION for extension in mapping)


def _file_declares_rust(name: str, root: Path | None) -> bool:
    """Say whether the declaration file *name* under *root* serves ``.rs``.

    Returns
    -------
    bool
        True when it does.

    Raises
    ------
    ManifestError
        If there is no directory to resolve it against, or it cannot be read.
    """
    if root is None:
        message = f"the language server file {name!r} has no directory"
        raise ManifestError(message)
    return declares_rust(read_object(root / name, required=True), root)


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
    match servers:
        case None:
            return False
        case str():
            return _file_declares_rust(servers, root)
        case list():
            # A list, not a generator, so a bad item after a Rust one is checked.
            found = [declares_rust(item, root) for item in servers]
        case dict():
            found = list(itertools.starmap(_server_serves_rust, servers.items()))
        case _:
            message = f"a language server declaration is a {type(servers).__name__}"
            raise ManifestError(message)
    return any(found)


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
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def is_loadable(record: dict[str, typ.Any]) -> bool:
    """Say whether some Claude Code session could still load an installation.

    Claude Code does not prune the record of a project that has been deleted,
    and no session can start in a directory that is not there.

    Parameters
    ----------
    record : dict[str, Any]
        One entry of ``installed_plugins.json``.

    Returns
    -------
    bool
        False only for a project or local installation whose ``projectPath`` is
        certainly not a directory.
    """
    project = record.get("projectPath")
    if record.get("scope") not in PROJECT_SCOPES or not isinstance(project, str):
        return True
    try:
        return stat.S_ISDIR(Path(project).stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        # A directory that cannot be examined may still hold sessions.
        return True


def _declared_directory(settings_file: Path, marketplace: str) -> object:
    """Find the directory a settings file declares for a marketplace.

    Returns
    -------
    object
        The declared path, or None when the file declares no directory.

    Raises
    ------
    ManifestError
        If the settings file cannot be read.
    """
    declared = read_object(settings_file).get("extraKnownMarketplaces")
    entry = declared.get(marketplace) if isinstance(declared, dict) else None
    source = entry.get("source") if isinstance(entry, dict) else None
    if isinstance(source, dict) and source.get("source") == "directory":
        return source.get("path")
    return None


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
    candidates.extend(
        _declared_directory(path, marketplace) for path in settings_files
    )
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
