"""Support for the Rust language-server plugin helper's tests.

The helper is a role file, not a package, so it is loaded by path. The writers
here build the files Claude Code keeps, so that each test can describe only the
layout it is about.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import types

HELPER = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/rust_glancer"
    / "files/rust_lsp_plugins.py"
)
RUST = {"srv": {"command": "srv", "extensionToLanguage": {".rs": "rust"}}}
PYTHON = {"srv": {"command": "srv", "extensionToLanguage": {".py": "python"}}}


def load_helper() -> types.ModuleType:
    """Load the helper as a module.

    Returns
    -------
    types.ModuleType
        The imported helper.

    Raises
    ------
    ImportError
        If the helper cannot be found.
    """
    spec = importlib.util.spec_from_file_location("rust_lsp_plugins", HELPER)
    if spec is None or spec.loader is None:
        message = f"cannot import {HELPER}"
        raise ImportError(message)
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up by name while the class is being built.
    sys.modules[spec.name] = module
    # A bytecode cache would land inside the role directory, which is shipped.
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def write_json(path: Path, document: object) -> Path:
    """Write *document* as JSON, creating parents.

    Parameters
    ----------
    path : Path
        The file to write.
    document : object
        The JSON document.

    Returns
    -------
    Path
        *path*.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def write_settings(config: Path, plugins: dict[str, object], **extra: object) -> Path:
    """Write a settings file enabling *plugins*.

    Parameters
    ----------
    config : Path
        Claude Code's configuration directory.
    plugins : dict[str, object]
        The ``enabledPlugins`` map.
    **extra : object
        Further top-level settings.

    Returns
    -------
    Path
        The settings file.
    """
    return write_json(config / "settings.json", {"enabledPlugins": plugins, **extra})


def install_plugin(
    config: Path,
    plugin_id: str,
    manifest: dict[str, object] | None,
    declarations: dict[str, object] | None = None,
) -> Path:
    """Record an installed plugin the way Claude Code does.

    Parameters
    ----------
    config : Path
        Claude Code's configuration directory.
    plugin_id : str
        The ``plugin@marketplace`` identifier.
    manifest : dict[str, object] | None
        The installed ``plugin.json``, or None for a copy without one.
    declarations : dict[str, object] | None
        The recorded ``entryDeclarations``, or None to record none.

    Returns
    -------
    Path
        The installed copy.
    """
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


def directory_marketplace(root: Path, entry: dict[str, object]) -> Path:
    """Declare a directory marketplace ``m`` holding *entry* and enable ``p@m``.

    Parameters
    ----------
    root : Path
        Claude Code's configuration directory; the marketplace is ``root/m``.
    entry : dict[str, object]
        The fields of plugin ``p``'s entry, beside its name.

    Returns
    -------
    Path
        The settings file.
    """
    market = root / "m"
    write_json(
        market / ".claude-plugin/marketplace.json",
        {"name": "m", "plugins": [{"name": "p", **entry}]},
    )
    return write_settings(
        root,
        {"p@m": True},
        extraKnownMarketplaces={
            "m": {"source": {"source": "directory", "path": str(market)}}
        },
    )
