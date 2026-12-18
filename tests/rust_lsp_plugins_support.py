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
