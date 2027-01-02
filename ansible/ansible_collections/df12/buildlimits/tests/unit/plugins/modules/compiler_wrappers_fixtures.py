"""Builders shared by the compiler_wrappers planning and module tests.

The planner is exercised against an in-memory store, while the module is run
against real files that a stand-in executor applies its edits to. Both need the
same wrapper paths and the same arguments, so they live here rather than in
whichever test module happened to need them first.
"""

from __future__ import annotations

import ast
import json
import tomllib
import typing as typ
from pathlib import Path

import tomlkit
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    wrapper_values as values,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_files import (
    read_current,
    save_record,
    split_key,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_handover import (
    Entry,
    Reading,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

ADAPTER = "/home/dev/.local/bin/build-limits-rustc"
RUSTDOC = "/home/dev/.local/bin/build-limits-rustdoc"
NOTDEADYET = "/home/dev/.local/bin/notdeadyet"
FLAG_KEY: typ.Final = "env.FLAG"
FORMATS: typ.Final = ("json", "toml")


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
    node = read_current(path, format_, key)
    return values.reading_of(node, None, (path, key)).text


def readings(
    store: cabc.Mapping[tuple[str, str], str | None],
) -> dict[tuple[str, str], Reading]:
    """Present an in-memory store as the planner's readings of text values.

    Parameters
    ----------
    store
        Each address's text, or ``None`` when absent.

    Returns
    -------
    dict[tuple[str, str], Reading]
        The readings.
    """
    return {address: Reading(text, None) for address, text in store.items()}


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


def store_value(path: Path, form: str, value: object) -> None:
    """Write ``env.FLAG`` holding *value*, beside an entry added by hand.

    Parameters
    ----------
    path
        The file to write.
    form
        ``json`` or ``toml``.
    value
        The value stored under the key.
    """
    document = {"env": {"FLAG": value, "MINE": 7}}
    dump = json.dumps if form == "json" else tomlkit.dumps
    path.write_text(dump(document), "utf-8")


def stored_env(path: Path, form: str) -> dict[str, object]:
    """Return the stored ``env`` table.

    Parameters
    ----------
    path
        The file to read.
    form
        ``json`` or ``toml``.

    Returns
    -------
    dict[str, object]
        The table.
    """
    text = path.read_text(encoding="utf-8")
    return (json.loads if form == "json" else tomllib.loads)(text)["env"]


def recorded_arguments(
    directory: Path, form: str, written: str, state: str = "present"
) -> tuple[Path, dict[str, object]]:
    """Return the managed file and arguments, with a record of *written*.

    Parameters
    ----------
    directory
        Where the file and record live.
    form
        ``json`` or ``toml``.
    written
        The text the record says was written.
    state
        The direction of the run.

    Returns
    -------
    tuple[Path, dict[str, object]]
        The managed file and the module arguments.
    """
    path = directory / f"settings.{form}"
    record = directory / "handover.json"
    save_record(str(record), [Entry(str(path), form, FLAG_KEY, None, written)])
    setting = {"path": str(path), "format": form, "key": FLAG_KEY, "value": written}
    return path, {"state": state, "record": str(record), "settings": [setting]}


def apply_planned(result: dict[str, object]) -> None:
    """Make the edits the module planned.

    Parameters
    ----------
    result
        The payload the module returned.
    """
    for change in planned_changes(result):
        write_change(change)


def converted_value(text: str) -> object:
    """Return what Ansible makes of *text*.

    Parameters
    ----------
    text
        The text given to Ansible.

    Returns
    -------
    object
        The converted value.
    """
    return ast.literal_eval(text)
