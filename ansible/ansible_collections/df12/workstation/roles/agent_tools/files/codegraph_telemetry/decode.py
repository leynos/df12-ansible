"""Decode journal entries back into schema-checked telemetry records.

The sampler reads these entries from the journal, where any local process able
to write to the journal socket could have forged them. Decoding therefore
re-applies the schema: an entry with an unknown source or event, a source that
may not emit that event, or an off-schema field value never becomes a metric
label. Who actually sent a record is a separate question that the consumer
answers from journald's own trusted fields.
"""

from __future__ import annotations

import typing as typ

from . import schema

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class Record(typ.NamedTuple):
    """One validated telemetry record."""

    source: str
    event: str
    fields: cabc.Mapping[str, str | int | float]


def _text(entry: cabc.Mapping[str, object], key: str) -> str | None:
    """Return a journal field only when it is a single string.

    Returns
    -------
    str | None
        The string value, or ``None`` for an absent, repeated or binary field.
    """
    value = entry.get(key)
    return value if isinstance(value, str) else None


def decode_entry(entry: cabc.Mapping[str, object]) -> Record | None:
    """Decode one journal JSON entry, or reject it.

    Parameters
    ----------
    entry : mapping[str, object]
        One entry from ``journalctl --output=json``.

    Returns
    -------
    Record | None
        The record, with off-schema fields dropped, or ``None`` when the
        entry is not valid schema-version telemetry.
    """
    prefix = schema.FIELD_PREFIX
    if _text(entry, f"{prefix}SCHEMA") != str(schema.SCHEMA_VERSION):
        return None
    source = _text(entry, f"{prefix}SOURCE")
    event = _text(entry, f"{prefix}EVENT")
    if source is None or event is None:
        return None
    spec = schema.EVENTS.get(event)
    if spec is None or source not in spec.sources:
        return None
    fields: dict[str, str | int | float] = {}
    for name in spec.fields:
        text = _text(entry, f"{prefix}{name}")
        parsed = None if text is None else schema.parse_value(schema.FIELDS[name], text)
        if parsed is not None:
            fields[name.lower()] = parsed
    return Record(source, event, fields)
