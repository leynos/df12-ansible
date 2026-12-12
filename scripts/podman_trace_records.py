#!/usr/bin/env python3
"""Read the `podman` operation trace the CI wrapper writes.

The Molecule lane reaches the container runtime through the `podman` on PATH,
so the trace written by ``scripts/podman-trace/podman`` is a complete account
of the lane's contact with Podman. This module owns the trace's vocabulary and
its parsing: the fields the wrapper may write, the tokens each field may hold,
and the one reading that turns a line into a record.

The trace is deliberately anonymous, so the fields read here are exactly the
fields the wrapper writes. A line carrying anything else is refused rather than
ignored, which is what keeps a leaked path or environment value from reaching a
retained artefact unnoticed.
"""

from __future__ import annotations

import dataclasses
import json
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

__all__ = [
    "ALLOWED_FIELDS",
    "DIRECTIONS",
    "NAMED_SUBCOMMANDS",
    "SUBCOMMANDS",
    "TraceError",
    "TraceRecord",
    "load_trace",
    "parse_record",
]

# The fields the wrapper is allowed to write. Naming them means a trace line
# carrying anything else is refusable, which is a redaction check rather than a
# parsing convenience.
ALLOWED_FIELDS: typ.Final = frozenset({
    "subcommand",
    "direction",
    "scenario",
    "status",
    "elapsed_ms",
})
SUBCOMMANDS: typ.Final = ("mount", "unmount", "cp", "exec", "other")
DIRECTIONS: typ.Final = ("to_container", "from_container", "none")
# The subcommands counted in their own right; anything else falls under `other`.
NAMED_SUBCOMMANDS: typ.Final = frozenset({"mount", "cp", "exec"})


class TraceError(RuntimeError):
    """A trace file could not be read as the wrapper writes it."""


@dataclasses.dataclass(frozen=True, slots=True)
class TraceRecord:
    """One intercepted `podman` call.

    Attributes
    ----------
    subcommand
        One of :data:`SUBCOMMANDS`.
    direction
        For a copy, one of :data:`DIRECTIONS`; ``none`` otherwise.
    scenario
        The instance suffix of the scenario that made the call, which is how
        the reduction is grouped.
    status
        The child's exit status, which is how a failed mount is told from a
        successful one.
    elapsed_ms
        Wall time in milliseconds, or ``None`` when the shell could not read a
        sub-second clock. An unknown time is recorded as unknown rather than as
        zero, which would drag every duration towards an instant.
    """

    subcommand: str
    direction: str
    scenario: str
    status: int
    elapsed_ms: int | None

    @property
    def succeeded(self) -> bool:
        """Whether the call reported success."""
        return self.status == 0


def _required(document: cabc.Mapping[str, object], name: str, position: str) -> object:
    """Return one required field of a trace line.

    Returns
    -------
    object
        The field's raw value, unvalidated.

    Raises
    ------
    TraceError
        When the field is absent, which means the line was not written by the
        wrapper this module understands.
    """
    if name not in document:
        message = f"{position}: trace line has no {name!r}"
        raise TraceError(message)
    return document[name]


def _whole_number(value: object, name: str, position: str) -> int | None:
    """Return one optional integer field, refusing anything else.

    Returns
    -------
    int | None
        The integer, or ``None`` for JSON ``null``.

    Raises
    ------
    TraceError
        When the value is neither an integer nor JSON ``null``. A boolean is
        refused too: JSON ``true`` is not an exit status.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        message = f"{position}: {name} is neither an integer nor null"
        raise TraceError(message)
    return value


def _scenario(document: cabc.Mapping[str, object], position: str) -> str:
    """Read the optional scenario field, refusing anything but a string.

    Returns
    -------
    str
        The instance suffix the wrapper wrote, or the empty string when the
        field is absent, which is how a caller without a suffix is grouped.

    Raises
    ------
    TraceError
        When the field is present but is not a string. The suffix becomes a
        dictionary key in the reduction and an unescaped cell in the rendered
        table, so a number, list or object here must be refused rather than
        coerced: the wrapper writes no such value, and its rendering through
        ``str()`` would carry the coercion into a retained artefact.
    """
    if "scenario" not in document:
        return ""
    value = document["scenario"]
    if not isinstance(value, str):
        message = f"{position}: scenario is not a string"
        raise TraceError(message)
    return value


_TOKENS: typ.Final = {
    "subcommand": (SUBCOMMANDS, "subcommand token"),
    "direction": (DIRECTIONS, "copy direction"),
}


def _token(document: cabc.Mapping[str, object], name: str, position: str) -> str:
    """Read one field that must be a member of its fixed set of tokens.

    Parameters
    ----------
    document
        The trace line being parsed.
    name
        The field to read, as the wrapper writes it. The field's accepted
        tokens and its name in a refusal come from :data:`_TOKENS`.
    position
        How to name the line in an error.

    Returns
    -------
    str
        The token read.

    Raises
    ------
    TraceError
        When the field is absent, or holds something outside its accepted
        tokens.
    """
    allowed, label = _TOKENS[name]
    token = str(_required(document, name, position))
    if token not in allowed:
        message = f"{position}: unknown {label}"
        raise TraceError(message)
    return token


def _document(line: str, position: str) -> cabc.Mapping[str, object]:
    """Decode one trace line into the object the wrapper wrote.

    Parameters
    ----------
    line
        One non-blank line of the trace file.
    position
        How to name the line in an error.

    Returns
    -------
    collections.abc.Mapping
        The line's fields.

    Raises
    ------
    TraceError
        When the line is not JSON, is not an object, or carries a field
        outside :data:`ALLOWED_FIELDS`.
    """
    try:
        document = json.loads(line)
    except ValueError as error:
        message = f"{position}: not JSON"
        raise TraceError(message) from error
    if not isinstance(document, dict):
        message = f"{position}: trace line is not an object"
        raise TraceError(message)
    unexpected = frozenset(document) - ALLOWED_FIELDS
    if unexpected:
        message = f"{position}: trace line carries {len(unexpected)} unallowed field(s)"
        raise TraceError(message)
    return document


def parse_record(line: str, position: str) -> TraceRecord:
    """Parse one trace line, refusing anything the wrapper cannot have written.

    Parameters
    ----------
    line
        One non-blank line of the trace file.
    position
        How to name the line in an error, usually ``path:number``.

    Returns
    -------
    TraceRecord
        The parsed call.

    Raises
    ------
    TraceError
        When the line is not an object, carries a field outside
        :data:`ALLOWED_FIELDS`, or names a subcommand, direction, scenario or
        exit status the wrapper cannot produce. The field *names* are counted
        rather than repeated, because a leaked field's name is itself part of
        the leak.
    """
    # Each field is read through one helper, so every refusal names the field
    # it belongs to with no near-identical branch repeated here.
    document = _document(line, position)
    subcommand = _token(document, "subcommand", position)
    direction = _token(document, "direction", position)
    status = _whole_number(_required(document, "status", position), "status", position)
    if status is None:
        message = f"{position}: status is null"
        raise TraceError(message)
    elapsed = _whole_number(
        _required(document, "elapsed_ms", position), "elapsed_ms", position
    )
    return TraceRecord(
        subcommand=subcommand,
        direction=direction,
        scenario=_scenario(document, position),
        status=status,
        elapsed_ms=elapsed,
    )


def load_trace(path: Path) -> list[TraceRecord]:
    """Read a trace file written by the `podman` wrapper.

    Parameters
    ----------
    path
        The file ``PODMAN_TRACE_FILE`` named.

    Returns
    -------
    list[TraceRecord]
        Every recorded call, in file order. A blank line is skipped: a partial
        final write is not a malformed record.

    Raises
    ------
    TraceError
        When the file cannot be read at all, or when any line cannot be read as
        a trace record. The line's error names the position, because several
        scenarios append to one file and only the position can say which writer
        went wrong. The file-level refusal names the path and the situation: a
        raw :class:`OSError` would escape the caller's declared failure path
        and reach the log as a traceback instead of as a report.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as failure:
        message = f"{path}: could not be read"
        raise TraceError(message) from failure
    records: list[TraceRecord] = []
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip():
            records.append(parse_record(line, f"{path}:{number}"))
    return records
