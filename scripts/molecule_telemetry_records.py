"""Decode the scheduler's retained JSON lines into fixed record shapes.

The scheduler writes a bounded JSONL schema. Readers need only the fields that
establish run identity, scenario membership, outcomes, ordering and duration;
unknown or malformed lines remain ``None`` so a partial final write cannot
erase valid records beside it.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import dataclasses
import json

__all__ = ["TelemetryRecord", "parse_telemetry_line"]


@dataclasses.dataclass(frozen=True, slots=True)
class TelemetryRecord:
    """One scheduler record with the bounded fields readers consume.

    Attributes
    ----------
    event
        Lifecycle point such as ``start`` or ``finish``, when present.
    operation
        Scheduler operation that owns the event, when present.
    trace
        Bounded run identity, or ``None`` when the record has none.
    scenario
        Bounded scheduled scenario identity, or ``None`` when absent.
    outcome
        Recorded scenario result, or ``None`` when it was not measured.
    elapsed_ms
        Whole-millisecond duration, or ``None`` when it was not measured.
    ordinal
        Scenario's position in the scheduler's run order, when present.
    """

    event: str | None
    operation: str | None
    trace: str | None
    scenario: str | None
    outcome: str | None
    elapsed_ms: int | None
    ordinal: int | None


def parse_telemetry_line(line: str) -> TelemetryRecord | None:
    r"""Decode one complete JSONL record, or return ``None`` for unusable data.

    Parameters
    ----------
    line
        One line from the retained scheduler telemetry file.

    Returns
    -------
    TelemetryRecord | None
        A fixed-field record for a JSON object, even when its event fields are
        incomplete; otherwise ``None`` for malformed JSON or a non-object.
        Optional values with an invalid type are left unmeasured rather than
        leaking arbitrary JSON values.

    Examples
    --------
    >>> record = parse_telemetry_line(
    ...     '{"event":"finish","operation":"scenario.process",'
    ...     '"scenario":"packages","elapsed_ms":1200}'
    ... )
    >>> (record.scenario, record.elapsed_ms)
    ('packages', 1200)
    >>> parse_telemetry_line('{broken') is None
    True
    """
    try:
        value = json.loads(line)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None

    return TelemetryRecord(
        event=_optional_text(value.get("event")),
        operation=_optional_text(value.get("operation")),
        trace=_optional_text(value.get("trace")),
        scenario=_optional_text(value.get("scenario")),
        outcome=_optional_text(value.get("outcome")),
        elapsed_ms=_optional_integer(value.get("elapsed_ms")),
        ordinal=_optional_integer(value.get("ordinal")),
    )


def _optional_text(value: object) -> str | None:
    """Keep text and treat every other JSON value as absent.

    Returns
    -------
    str | None
        The value when it is text, otherwise ``None``.
    """
    return value if isinstance(value, str) else None


def _optional_integer(value: object) -> int | None:
    """Keep whole numbers but exclude booleans.

    Returns
    -------
    int | None
        The value when it is an integer other than ``bool``, otherwise
        ``None``.
    """
    return value if isinstance(value, int) and not isinstance(value, bool) else None
