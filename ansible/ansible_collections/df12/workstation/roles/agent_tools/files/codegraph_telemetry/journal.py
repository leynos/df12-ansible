"""Emit schema-checked CodeGraph telemetry as native journal datagrams.

The datagram form follows ADR 0013: ASCII ``KEY=value`` lines in one datagram
to the journal's native socket, no binary framing, a hard size cap, and
best-effort delivery. Emission never raises, blocks or changes the caller's
behaviour: a missing journal socket, a full socket buffer or an off-schema
value drops the record or the field, and the caller carries on.
"""

from __future__ import annotations

import socket
import typing as typ

from . import schema

if typ.TYPE_CHECKING:
    import collections.abc as cabc

JOURNAL_SOCKET = "/run/systemd/journal/socket"
SYSLOG_IDENTIFIER = "codegraph-telemetry"
_PRIORITY_INFO = "6"


class Sink(typ.Protocol):
    """Where encoded datagrams go, injectable so emission can be tested."""

    def send(self, payload: bytes) -> bool:
        """Deliver one datagram and return whether it was accepted."""

    def close(self) -> None:
        """Release any resource the sink holds."""


class DatagramSink:
    """A lazily opened, non-blocking datagram socket to the journal."""

    def __init__(self, path: str = JOURNAL_SOCKET) -> None:
        """Target the journal socket at ``path``; nothing opens until a send."""
        self._path = path
        self._socket: socket.socket | None = None

    def send(self, payload: bytes) -> bool:
        """Send ``payload`` without blocking.

        Returns
        -------
        bool
            Whether the journal accepted the datagram. A missing socket or a
            full buffer is a dropped record, never an error.
        """
        try:
            if self._socket is None:
                opened = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                opened.settimeout(0)
                self._socket = opened
            self._socket.sendto(payload, self._path)
        except OSError:
            return False
        return True

    def close(self) -> None:
        """Close the socket if one was opened."""
        if self._socket is not None:
            self._socket.close()
            self._socket = None


def encode_record(
    source: str, event: str, fields: cabc.Mapping[str, object]
) -> bytes | None:
    """Encode one record, dropping each off-schema field individually.

    Parameters
    ----------
    source : str
        The emitting component; it must be allowed to emit ``event``.
    event : str
        An event in the fixed catalogue.
    fields : mapping[str, object]
        Lower-case field names mapped to native values.

    Returns
    -------
    bytes | None
        The datagram, or ``None`` when the source, event or size is invalid.
    """
    spec = schema.EVENTS.get(event)
    if spec is None or source not in spec.sources:
        return None
    lines = [
        f"MESSAGE=codegraph telemetry {event}",
        f"PRIORITY={_PRIORITY_INFO}",
        f"SYSLOG_IDENTIFIER={SYSLOG_IDENTIFIER}",
        f"{schema.FIELD_PREFIX}SCHEMA={schema.SCHEMA_VERSION}",
        f"{schema.FIELD_PREFIX}SOURCE={source}",
        f"{schema.FIELD_PREFIX}EVENT={event}",
    ]
    for name, value in fields.items():
        key = name.upper()
        field = schema.FIELDS.get(key) if key in spec.fields else None
        text = None if field is None else schema.render_value(field, value)
        if text is not None:
            lines.append(f"{schema.FIELD_PREFIX}{key}={text}")
    payload = ("\n".join(lines) + "\n").encode("ascii")
    return payload if len(payload) <= schema.MAX_RECORD_BYTES else None


class Emitter:
    """Validate and send records; every failure is a silent drop."""

    def __init__(self, sink: Sink | None = None) -> None:
        """Send through ``sink``, or through the journal socket by default."""
        self._sink: Sink = DatagramSink() if sink is None else sink
        self._is_closed = False

    def emit(self, source: str, event: str, **fields: object) -> bool:
        """Emit one record on a best-effort basis.

        Parameters
        ----------
        source : str
            The emitting component.
        event : str
            An event in the fixed catalogue.
        **fields : object
            Lower-case field names mapped to native values.

        Returns
        -------
        bool
            Whether the journal accepted the record. Callers must not act on
            it: telemetry never participates in a decision.
        """
        payload = encode_record(source, event, fields)
        return payload is not None and not self._is_closed and self._sink.send(payload)

    def close(self) -> None:
        """Release the sink; later emissions are dropped rather than reopening it."""
        self._is_closed = True
        self._sink.close()
