"""The fixed CodeGraph telemetry schema.

Every record is a native systemd journal datagram whose authored fields all
carry the ``CODEGRAPH_`` prefix. This module is the single definition of which
sources may emit which events, which fields each event may carry, and the
closed vocabulary or numeric range of every field. The emitter validates
against it before sending and the sampler validates against it after reading,
so a value outside the schema never reaches a metric label.

Restricted telemetry fields are deliberately low-cardinality: a token from a
fixed vocabulary, a bounded counter or a bounded duration. They never carry a
path, a process identifier, a credential, a payload or free-form error text.
Operator diagnostics that may name a path stay in each component's own
messages and are not part of this schema. See
``docs/adrs/adr-0023-codegraph-telemetry-path.md``.
"""

from __future__ import annotations

import enum
import math
import re
import types
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

SCHEMA_VERSION = 1
FIELD_PREFIX = "CODEGRAPH_"
MAX_RECORD_BYTES = 8192
NUMERIC_LIMIT = 10**12

_COUNTER_PATTERN = re.compile(r"[0-9]{1,13}")
_DURATION_PATTERN = re.compile(r"[0-9]{1,13}(\.[0-9]{1,3})?")


class Kind(enum.Enum):
    """How a field's value is validated and rendered."""

    TOKEN = enum.auto()
    COUNTER = enum.auto()
    DURATION = enum.auto()


class FieldSpec(typ.NamedTuple):
    """One field's kind and, for a token, its closed vocabulary."""

    kind: Kind
    tokens: frozenset[str] = frozenset()


class EventSpec(typ.NamedTuple):
    """The sources allowed to emit an event and the fields it may carry."""

    sources: frozenset[str]
    fields: frozenset[str]


def _tokens(*values: str) -> FieldSpec:
    """Build a token field over a closed vocabulary.

    Returns
    -------
    FieldSpec
        A token field accepting exactly ``values``.
    """
    return FieldSpec(Kind.TOKEN, frozenset(values))


_COUNTER = FieldSpec(Kind.COUNTER)
_DURATION = FieldSpec(Kind.DURATION)

FIELDS: cabc.Mapping[str, FieldSpec] = types.MappingProxyType({
    "OUTCOME": _tokens(
        "healthy", "skipped", "restarted", "restart_suppressed", "restart_failed"
    ),
    "SKIP_REASON": _tokens(
        "state_unavailable",
        "engine_inactive",
        "engine_restarted",
        "startup_grace",
    ),
    "PROBE_FAILURE": _tokens(
        "socket_unavailable",
        "initialize_timeout",
        "disconnected",
        "invalid_response",
        "other",
    ),
    "HISTORY": _tokens("ok", "damaged", "unreadable", "unwritable"),
    "ATTEMPT": _COUNTER,
    "ATTEMPTS": _COUNTER,
    "RESTARTS_IN_WINDOW": _COUNTER,
    "ELAPSED_SECONDS": _DURATION,
    "RESTART_REASON": _tokens("liveness_check", "provisioning"),
    "RESTART_ACTION": _tokens("restart", "start"),
})

EVENTS: cabc.Mapping[str, EventSpec] = types.MappingProxyType({
    "engine_probe": EventSpec(
        frozenset({"liveness"}),
        frozenset({
            "OUTCOME",
            "SKIP_REASON",
            "PROBE_FAILURE",
            "HISTORY",
            "ATTEMPT",
            "ATTEMPTS",
            "RESTARTS_IN_WINDOW",
            "ELAPSED_SECONDS",
        }),
    ),
    "engine_restart": EventSpec(
        frozenset({"liveness", "provisioning"}),
        frozenset({"RESTART_REASON", "RESTART_ACTION"}),
    ),
})


def _render_token(spec: FieldSpec, value: object) -> str | None:
    """Render a token only when it is in the field's vocabulary.

    Returns
    -------
    str | None
        The wire text, or ``None`` when ``value`` is off-schema.
    """
    return value if isinstance(value, str) and value in spec.tokens else None


def _render_counter(_spec: FieldSpec, value: object) -> str | None:
    """Render a whole number within the numeric limit.

    Returns
    -------
    str | None
        The wire text, or ``None`` when ``value`` is off-schema.
    """
    if isinstance(value, int) and 0 <= value <= NUMERIC_LIMIT:
        return str(value)
    return None


def _render_duration(_spec: FieldSpec, value: object) -> str | None:
    """Render a finite number within the numeric limit, to milliseconds.

    Returns
    -------
    str | None
        The wire text, or ``None`` when ``value`` is off-schema.
    """
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    if not 0 <= value <= NUMERIC_LIMIT:
        return None
    return f"{round(float(value), 3):.3f}"


_RENDERERS: cabc.Mapping[Kind, cabc.Callable[[FieldSpec, object], str | None]] = (
    types.MappingProxyType({
        Kind.TOKEN: _render_token,
        Kind.COUNTER: _render_counter,
        Kind.DURATION: _render_duration,
    })
)


def render_value(spec: FieldSpec, value: object) -> str | None:
    """Render a native value as the wire text the schema permits.

    Parameters
    ----------
    spec : FieldSpec
        The field's kind and vocabulary.
    value : object
        The value an emitter supplied.

    Returns
    -------
    str | None
        The canonical text, or ``None`` when ``value`` is outside the schema.
        A boolean is never a counter or a duration.
    """
    if isinstance(value, bool) and spec.kind is not Kind.TOKEN:
        return None
    return _RENDERERS[spec.kind](spec, value)


def parse_value(spec: FieldSpec, text: str) -> str | int | float | None:
    """Parse wire text into a native value, rejecting anything off-schema.

    Parameters
    ----------
    spec : FieldSpec
        The field's kind and vocabulary.
    text : str
        The journal field's value.

    Returns
    -------
    str | int | float | None
        The token, counter or duration, or ``None`` when ``text`` is not a
        value the emitter could have produced.
    """
    if spec.kind is Kind.TOKEN:
        return text if text in spec.tokens else None
    pattern = _COUNTER_PATTERN if spec.kind is Kind.COUNTER else _DURATION_PATTERN
    if not pattern.fullmatch(text):
        return None
    number = int(text) if spec.kind is Kind.COUNTER else float(text)
    return number if number <= NUMERIC_LIMIT else None
