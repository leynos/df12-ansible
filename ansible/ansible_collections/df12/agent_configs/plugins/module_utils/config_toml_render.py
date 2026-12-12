"""Render generated TOML with stable ordering and bounded array nesting.

Table sections and array-of-table rows share the same section-body renderer,
so scalar ordering and nested-table handling stay consistent across both TOML
shapes.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import re
import typing as typ

if typ.TYPE_CHECKING:
    from .config_types import TomlMapping, TomlValue


def _toml_key(key: str) -> str:
    """Quote keys that cannot use TOML's bare-key syntax.

    Returns
    -------
    str
        Bare or JSON-quoted key.
    """
    if re.match(r"^[A-Za-z0-9_-]+$", key):
        return key
    return json.dumps(key, ensure_ascii=False)


def _toml_scalar(value: TomlValue) -> str:
    """Render a supported scalar without accepting non-finite numbers.

    Returns
    -------
    str
        TOML scalar syntax.

    Raises
    ------
    TypeError
        For non-finite floats or an unsupported scalar type.
    """
    match value:
        case bool():
            return "true" if value else "false"
        case int():
            return str(value)
        case float():
            if math.isinf(value) or math.isnan(value):
                message = "TOML does not support NaN or infinity"
                raise TypeError(message)
            return repr(value)
        case str():
            return json.dumps(value, ensure_ascii=False)
        case dt.datetime() | dt.date() | dt.time():
            return value.isoformat()
        case _:
            message = f"Unsupported TOML scalar type: {type(value).__name__}"
            raise TypeError(message)


def _is_list_of_dicts(value: TomlValue) -> typ.TypeGuard[list[TomlMapping]]:
    """Distinguish non-empty arrays of tables from scalar arrays.

    Returns
    -------
    bool
        Whether every item is a mapping and at least one item exists.
    """
    if not isinstance(value, list) or not value:
        return False
    return all(isinstance(item, dict) for item in value)


def _toml_value(value: TomlValue) -> str:
    """Render a scalar or scalar array without flattening arrays of tables.

    Returns
    -------
    str
        TOML value syntax.

    Raises
    ------
    TypeError
        When a table array is passed to the scalar-array renderer.
    """
    if isinstance(value, list):
        if _is_list_of_dicts(value):
            message = "List of dicts must be rendered as an array of tables"
            raise TypeError(message)
        return "[" + ", ".join(_toml_scalar(item) for item in value) + "]"
    return _toml_scalar(value)


@dataclasses.dataclass(slots=True)
class _TableItems:
    """Keep scalar, table, and table-array groups in their input order."""

    scalars: list[tuple[str, TomlValue]] = dataclasses.field(default_factory=list)
    tables: list[tuple[str, TomlMapping]] = dataclasses.field(default_factory=list)
    arrays: list[tuple[str, list[TomlMapping]]] = dataclasses.field(
        default_factory=list
    )

    @property
    def has_sections(self) -> bool:
        """Whether a table has any nested table or table-array sections.

        Returns
        -------
        bool
            Whether scalar entries need a separating blank line.
        """
        return bool(self.tables or self.arrays)


def _classify_items(mapping: TomlMapping) -> _TableItems:
    """Group entries without changing their order within each category.

    Returns
    -------
    _TableItems
        Scalar entries followed by nested tables and arrays of tables.
    """
    items = _TableItems()
    for key, value in mapping.items():
        if isinstance(value, dict):
            items.tables.append((key, value))
        elif _is_list_of_dicts(value):
            items.arrays.append((key, value))
        else:
            items.scalars.append((key, value))
    return items


def _write_scalars(lines: list[str], values: list[tuple[str, TomlValue]]) -> None:
    """Append scalar assignments in their original order."""
    lines.extend(f"{_toml_key(key)} = {_toml_value(value)}" for key, value in values)


def _write_tables(lines: list[str], prefix: list[str], items: _TableItems) -> None:
    """Render child tables with the existing between-section spacing."""
    for index, (key, value) in enumerate(items.tables):
        _toml_render_table(lines, [*prefix, key], value)
        if index != len(items.tables) - 1 or items.arrays:
            lines.append("")


def _write_nested_array_row(lines: list[str], row: TomlMapping) -> None:
    """Reject unsupported third-level arrays and dictionaries before rendering.

    Raises
    ------
    TypeError
        If the nested row itself contains a mapping or array of mappings.
    """
    for key, value in row.items():
        if _is_list_of_dicts(value):
            message = "Nested arrays of tables beyond two levels are not supported"
            raise TypeError(message)
        if isinstance(value, dict):
            message = "Nested dicts inside array-of-table items are not supported"
            raise TypeError(message)
        lines.append(f"{_toml_key(key)} = {_toml_value(value)}")


def _write_section_body(
    lines: list[str], prefix: list[str], items: _TableItems
) -> None:
    """Render a section's scalars and child tables, and the blank line between.

    A table header and an array row differ only in what precedes this: one
    writes ``[header]``, the other writes ``[[header]]`` for each row. From
    the first scalar onward they render identically, so the body is written
    once and the two callers differ only in the arrays they nest.
    """
    _write_scalars(lines, items.scalars)
    if items.scalars and items.has_sections:
        lines.append("")
    _write_tables(lines, prefix, items)


def _write_array_row(lines: list[str], prefix: list[str], row: TomlMapping) -> None:
    """Render one first-level array row and its supported nested children."""
    items = _classify_items(row)
    _write_section_body(lines, prefix, items)
    _write_arrays(lines, prefix, items.arrays, nested=True)


def _write_array_rows(
    lines: list[str],
    prefix: list[str],
    rows: list[TomlMapping],
    *,
    nested: bool,
) -> None:
    """Render one array's rows with bounded nested content."""
    header = ".".join(_toml_key(item) for item in prefix)
    for index, row in enumerate(rows):
        lines.append(f"[[{header}]]")
        if nested:
            _write_nested_array_row(lines, row)
        else:
            _write_array_row(lines, prefix, row)
        if index != len(rows) - 1:
            lines.append("")


def _write_arrays(
    lines: list[str],
    prefix: list[str],
    arrays: list[tuple[str, list[TomlMapping]]],
    *,
    nested: bool = False,
) -> None:
    """Render arrays with the established blank lines between groups."""
    for index, (key, rows) in enumerate(arrays):
        _write_array_rows(lines, [*prefix, key], rows, nested=nested)
        if index != len(arrays) - 1:
            lines.append("")


def _toml_render_table(
    lines: list[str], prefix: list[str], mapping: TomlMapping
) -> None:
    """Render one table while preserving category ordering and whitespace."""
    items = _classify_items(mapping)
    if prefix:
        header = ".".join(_toml_key(item) for item in prefix)
        lines.append(f"[{header}]")
    _write_section_body(lines, prefix, items)
    _write_arrays(lines, prefix, items.arrays)


def dump_toml(data: object) -> str:
    """Render a mapping as deterministic TOML with one final newline.

    Parameters
    ----------
    data
        Mapping whose scalar and nested entries should be rendered in order.

    Returns
    -------
    str
        TOML document with scalar entries before table sections.

    Raises
    ------
    TypeError
        If the root is not a mapping. Unsupported nested values are rejected by
        the scalar and array renderers.
    """
    if not isinstance(data, dict):
        message = "TOML root must be a mapping"
        raise TypeError(message)
    lines: list[str] = []
    _toml_render_table(lines, [], data)
    return "\n".join(lines).rstrip() + "\n"
