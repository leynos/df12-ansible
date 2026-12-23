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
directory, and no installation that a session could load is unread. Claude Code
records one installation per scope and project, loads one of them in a session
and does not fall back to another, so a missing copy leaves the plugin
unidentified unless it belongs to a project whose directory has gone. A plugin
from a remote source that is not installed has files nobody has read, so it is
unidentified. A plugin may declare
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
import dataclasses
import json
import sys
import typing as typ
from pathlib import Path

# The declarations module sits beside this file. ``python3 -I`` leaves the
# script's directory off the path, so it is added here, and no bytecode is
# written into the directory the role ships.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True

# ruff: ignore[module-import-not-at-top-of-file] - needs the path set above.
from rust_lsp_declarations import (
    ManifestError,
    declares_rust,
    entry_declares_rust,
    entry_plugin_root,
    installed_records,
    is_loadable,
    marketplace_entry,
    marketplace_roots,
    plugin_dir_declares_rust,
    read_object,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

NO_DECLARATION = (
    "no declaration of its language servers was found, or its own files were not read"
)
BUILTIN_SUFFIX = "@builtin"


@dataclasses.dataclass(slots=True)
class Evidence:
    """What has been learnt about one plugin so far.

    Attributes
    ----------
    entry_seen : bool
        Its marketplace entry, or Claude Code's record of it, was seen.
    files_read : bool
        Some copy of its own files was read.
    serves : bool
        Some declaration serves ``.rs``.
    unread : list[str]
        Loadable installations whose copy is not there.
    """

    entry_seen: bool = False
    files_read: bool = False
    serves: bool = False
    unread: list[str] = dataclasses.field(default_factory=list)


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


def _plugin_entries(path: Path) -> dict[str, object]:
    """Read one settings file's ``enabledPlugins`` map.

    Returns
    -------
    dict[str, object]
        The map, empty when the file has none.

    Raises
    ------
    ManifestError
        If the file cannot be read or the map is not an object.
    """
    plugins = read_object(path).get("enabledPlugins")
    if plugins is None:
        return {}
    if not isinstance(plugins, dict):
        message = f"{path} has an enabledPlugins that is not an object"
        raise ManifestError(message)
    return plugins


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
    state: dict[str, object] = {}
    for path in settings_files:
        state.update(_plugin_entries(path))
    return [plugin_id for plugin_id, value in state.items() if is_enabled(value)]


def _read_installation(evidence: Evidence, record: dict[str, typ.Any]) -> None:
    """Add what one installation record and its copy show."""
    install = record.get("installPath")
    if isinstance(install, str) and Path(install).is_dir():
        evidence.files_read = True
        evidence.serves |= plugin_dir_declares_rust(Path(install))
    else:
        scope = record.get("scope", "unscoped")
        evidence.unread.append(f"{install} ({scope})")
    declarations = record.get("entryDeclarations")
    if isinstance(declarations, dict):
        evidence.entry_seen = True
        evidence.serves |= declares_rust(declarations.get("lspServers"), None)


def _read_marketplace(evidence: Evidence, root: Path, name: str) -> None:
    """Add what one marketplace directory shows."""
    entry = marketplace_entry(root, name)
    if entry is None:
        return
    evidence.entry_seen = True
    evidence.files_read |= entry_plugin_root(root, entry) is not None
    evidence.serves |= entry_declares_rust(root, entry)


def _verdict(evidence: Evidence) -> bool | None:
    """Turn what was learnt about a plugin into its verdict.

    Returns
    -------
    bool | None
        True when it serves ``.rs``, False when it was read and does not, None
        when too little was read.

    Raises
    ------
    ManifestError
        If it was not seen to serve ``.rs`` and a loadable copy is missing.
    """
    if evidence.serves:
        return True
    if evidence.unread:
        copies = ", ".join(evidence.unread)
        message = f"the installed copy is missing: {copies}; reinstall or update it"
        raise ManifestError(message)
    return False if evidence.entry_seen and evidence.files_read else None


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
        marketplace or in Claude Code's record of the install, the plugin's own
        files were read, and no loadable installation is unread. None when the
        entry was not seen, or when the plugin's own files were not, however
        the rest reads.

    Raises
    ------
    ManifestError
        If a declaration is present but cannot be read, or if no declaration
        serves ``.rs`` and a loadable installation's copy is missing.
    """
    name, _, marketplace = plugin_id.partition("@")
    evidence = Evidence()
    for record in filter(is_loadable, installed_records(config_dir, plugin_id)):
        _read_installation(evidence, record)
    for root in marketplace_roots(config_dir, settings_files, marketplace):
        _read_marketplace(evidence, root, name)
    return _verdict(evidence)


def _identify(
    config_dir: Path, settings_files: list[Path], plugin_id: str
) -> tuple[bool | None, str]:
    """Inspect one plugin, keeping the reason when it cannot be identified.

    Returns
    -------
    tuple[bool | None, str]
        The verdict, and why it is None; the reason is empty otherwise.
    """
    try:
        verdict = inspect_plugin(config_dir, settings_files, plugin_id)
    except ManifestError as error:
        return None, str(error)
    return verdict, NO_DECLARATION if verdict is None else ""


def classify(
    config_dir: Path, settings_files: list[Path], ignore: frozenset[str]
) -> dict[str, typ.Any]:
    """Sort every enabled plugin into serving Rust, other or unidentified.

    A settings file that cannot be read lets ``ManifestError`` through.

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
        verdict, problem = _identify(config_dir, settings_files, plugin_id)
        if problem:
            problems[plugin_id] = problem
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
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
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
