"""Command line for emitting one telemetry record from a provisioning task.

``codegraph-telemetry-emit --source provisioning --event engine_restart
restart_reason=provisioning restart_action=restart`` sends one schema-checked
record. Emission is best-effort, so a dropped record still exits 0: a
provisioning run must never fail because telemetry could not be delivered.
Only a malformed command line is an error.
"""

from __future__ import annotations

import argparse
import typing as typ

from . import schema
from .journal import Emitter

if typ.TYPE_CHECKING:
    import collections.abc as cabc

USAGE_STATUS = 2


def _field(argument: str) -> tuple[str, object]:
    """Split one ``name=value`` argument, converting numbers by their schema.

    Returns
    -------
    tuple[str, object]
        The lower-case field name and its native value. A value the schema
        cannot parse stays text, and the emitter then drops the field.

    Raises
    ------
    argparse.ArgumentTypeError
        If the argument has no ``=``.
    """
    name, separator, text = argument.partition("=")
    if not separator or not name:
        message = f"expected name=value, got {argument!r}"
        raise argparse.ArgumentTypeError(message)
    spec = schema.FIELDS.get(name.upper())
    parsed = None if spec is None else schema.parse_value(spec, text)
    return name.lower(), text if parsed is None else parsed


def main(argv: cabc.Sequence[str], emitter: Emitter | None = None) -> int:
    """Emit one record described by ``argv``.

    Parameters
    ----------
    argv : sequence[str]
        The command line, minus the program name.
    emitter : Emitter | None
        The emitter to use; the journal socket by default.

    Returns
    -------
    int
        0 whether or not the journal accepted the record.
    """
    parser = argparse.ArgumentParser(prog="codegraph-telemetry-emit")
    parser.add_argument("--source", required=True)
    parser.add_argument("--event", required=True)
    parser.add_argument("fields", nargs="*", type=_field)
    namespace = parser.parse_args(argv)
    active = Emitter() if emitter is None else emitter
    try:
        active.emit(namespace.source, namespace.event, **dict(namespace.fields))
    finally:
        active.close()
    return 0
