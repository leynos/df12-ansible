# Copyright: (c) 2027, Leynos
# ISC License (see LICENSE in the collection root)
"""Write a unit's limits with ``set-property``, and record that it is doing so.

``set-property --runtime`` leaves drop-ins under the runtime directory until
they are removed. A process killed in between would leave them in force with
nothing to say who wrote them, so the values are recorded first, in the same
runtime directory but outside systemd's own, and both vanish together. The
record goes only once the drop-ins are gone and the manager has reloaded.
"""

from __future__ import annotations

import json
import os
import tempfile
import typing as typ
from pathlib import Path

from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    QueryError,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.unit_memory import (
    LIMIT_FILES,
    is_recorded_write,
    recorded_values,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible_collections.df12.buildlimits.plugins.module_utils.user_unit import (
        UserUnit,
    )


def record_path(runtime_dir: Path, unit: str) -> Path:
    """Return where the record for *unit* is kept.

    Returns
    -------
    Path
        A file in the role's own directory under the runtime directory.
    """
    return runtime_dir / "df12-buildlimits" / f"{unit}.set-property.json"


def read_optional(path: Path) -> str | None:
    """Return a file's text, or ``None`` when there is no such file.

    Returns
    -------
    str or None
        The text.

    Raises
    ------
    QueryError
        If the file exists and cannot be read as text.
    """
    try:
        return path.read_text()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as error:
        msg = f"cannot read {path}: {error}"
        raise QueryError(msg) from error


def read_record(path: Path, unit: str) -> dict[str, str] | None:
    """Return the recorded values, or ``None`` when no write is unfinished.

    Returns
    -------
    dict[str, str] or None
        One value for each limit.

    Raises
    ------
    QueryError
        If the record cannot be read or is not a record of this unit: it then
        shows no ownership, and somebody has to look at it.
    """
    text = read_optional(path)
    if text is None:
        return None
    values = recorded_values(text, unit)
    if values is None:
        msg = (
            f"{path} is not a record of limits written to {unit}. Inspect the "
            "unit's runtime drop-ins, remove that file, and run this again."
        )
        raise QueryError(msg)
    return values


def write_record(path: Path, unit: str, values: cabc.Mapping[str, str]) -> None:
    """Replace the record atomically, readable by its owner alone.

    Raises
    ------
    QueryError
        If it cannot be written, in which case nothing else may be.
    """
    try:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".record-")
        with os.fdopen(handle, "w") as stream:
            json.dump({"unit": unit, "values": dict(values)}, stream)
        Path(temporary).replace(path)
    except OSError as error:
        msg = f"cannot record the limits about to be written in {path}: {error}"
        raise QueryError(msg) from error


def remove_record(path: Path) -> None:
    """Remove the record of a write that is now finished.

    Raises
    ------
    QueryError
        If it cannot be removed.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        msg = f"cannot remove {path}: {error}"
        raise QueryError(msg) from error


def unfinished(unit: UserUnit) -> tuple[Path, ...] | None:
    """Return the drop-ins an unfinished write of ours left behind.

    Returns
    -------
    tuple[Path, ...] or None
        The files that hold the recorded values, perhaps none, or ``None`` when
        no write is unfinished.

    Raises
    ------
    QueryError
        If the record or a drop-in cannot be read.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the helpers.
    recorded = read_record(record_path(unit.runtime_dir, unit.name), unit.name)
    if recorded is None:
        return None
    found = zip(LIMIT_FILES, unit.runtime_drop_ins(), strict=True)
    texts = ((name, path, read_optional(path)) for name, path in found)
    return tuple(
        path
        for name, path, text in texts
        if text is not None and is_recorded_write(name, text, recorded)
    )


def drop_and_reload(unit: UserUnit, drop_ins: tuple[Path, ...]) -> None:
    """Remove *drop_ins*, reload and, only then, forget the write.

    Raises
    ------
    QueryError
        If the manager does not reload or the record cannot be removed.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the helpers.
    for path in drop_ins:
        path.unlink(missing_ok=True)
    unit.systemctl("daemon-reload")
    remove_record(record_path(unit.runtime_dir, unit.name))


def write_limits(unit: UserUnit, properties: cabc.Mapping[str, str]) -> None:
    """Write the limits to the kernel and leave no runtime drop-in behind.

    Raises
    ------
    QueryError
        If the write cannot be recorded, made or cleaned up after.
    """
    values = {name: properties[name] for name in LIMIT_FILES}
    write_record(record_path(unit.runtime_dir, unit.name), unit.name, values)
    # Absent before the call, so whatever is there afterwards was written by it.
    written = unit.runtime_drop_ins()
    try:
        unit.systemctl(
            "set-property",
            "--runtime",
            unit.name,
            *(f"{name}={value}" for name, value in values.items()),
        )
    except QueryError as write_error:
        try:
            drop_and_reload(unit, written)
        except QueryError as reload_error:
            msg = f"{write_error}; and then {reload_error}"
            raise QueryError(msg) from reload_error
        raise
    drop_and_reload(unit, written)
