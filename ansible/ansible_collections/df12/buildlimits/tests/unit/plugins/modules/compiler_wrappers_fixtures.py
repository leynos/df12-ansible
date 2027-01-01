"""Builders shared by the compiler_wrappers planning and module tests.

The planner is exercised against an in-memory store, while the module is run
against real files that a stand-in executor applies its edits to. Both need the
same wrapper paths and the same arguments, so they live here rather than in
whichever test module happened to need them first.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import tomlkit
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_files import (
    read_current,
    split_key,
)

ADAPTER = "/home/dev/.local/bin/build-limits-rustc"
RUSTDOC = "/home/dev/.local/bin/build-limits-rustdoc"
NOTDEADYET = "/home/dev/.local/bin/notdeadyet"


def read_value(path: str, format_: str, key: str) -> str | None:
    """Read one setting's value with no record of what was written to it.

    Parameters
    ----------
    path
        The configuration file.
    format_
        ``toml`` or ``json``.
    key
        The key path.

    Returns
    -------
    str | None
        The value, or ``None`` when the file or key is absent.
    """
    return read_current(path, format_, key)[0]


def write_change(change: dict[str, object]) -> None:
    """Apply one planned edit to its file, as the structured-file modules do.

    Parameters
    ----------
    change
        A planned edit naming its path, format, key, state, and value.
    """
    path = str(change["path"])
    parts = split_key(str(change["key"]))
    if change["format"] == "json":
        load, dump = json.loads, lambda doc: json.dumps(doc, indent=2)
    else:
        load, dump = tomlkit.parse, tomlkit.dumps
    try:
        document = load(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        document = load("{}" if change["format"] == "json" else "")
    node = document
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    if change["state"] == "present":
        node[parts[-1]] = change["value"]
    else:
        node.pop(parts[-1], None)
    Path(path).write_text(dump(document), encoding="utf-8")


def planned_changes(result: dict[str, object]) -> list[dict[str, object]]:
    """Return a module result's planned edits.

    Parameters
    ----------
    result
        The payload a module returned.

    Returns
    -------
    list[dict[str, object]]
        The edits the module planned, in the order it planned them.
    """
    return typ.cast("list[dict[str, object]]", result["changes"])


def module_args(tmp_path: Path, state: str = "present") -> dict[str, object]:
    """Build module arguments for a Cargo config and an agent's JSON settings.

    Parameters
    ----------
    tmp_path
        The directory the config, settings, and record files live in.
    state
        Whether the wrappers should be installed or retired.

    Returns
    -------
    dict[str, object]
        Arguments that install the wrappers across both files.
    """
    return {
        "state": state,
        "record": str(tmp_path / "state" / "handover.json"),
        "settings": [
            {
                "path": str(tmp_path / "config.toml"),
                "format": "toml",
                "key": "build.rustc-wrapper",
                "value": ADAPTER,
                "replaceable": [NOTDEADYET],
            },
            {
                "path": str(tmp_path / "config.toml"),
                "format": "toml",
                "key": "build.rustdoc",
                "value": RUSTDOC,
            },
            {
                "path": str(tmp_path / "settings.json"),
                "format": "json",
                "key": "env.RUSTC_WRAPPER",
                "value": ADAPTER,
                "replaceable": [NOTDEADYET],
            },
        ],
    }
