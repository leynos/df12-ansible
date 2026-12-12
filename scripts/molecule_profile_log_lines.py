"""Strip a retained log's presentation so its text can be read.

A retained Molecule log is written for a terminal, not for a parser. Two
things stand between its bytes and its meaning, and both are decided by the
environment the run happened in rather than by the run itself.

Molecule draws its playbook output inside a bordered box, and hard-wraps any
line wider than the display. A CI job retains the plain shape, because GitHub
Actions sets no colour variable and pipes stdout; a developer running the same
scenario sees the boxed one, drawn in colour. Reading both shapes as one is
what makes a local reading comparable with a retained one.

The border is written with escapes *inside* it: Molecule draws the box dim and
closes that colour before the space that follows the glyph, and a coloured
payload opens its own colour after the glyph on the same line. Colour is
therefore removed before the border is recognised. Recognising the border
first would work only for a run that happened not to colour it, and it would
fail silently, by reading the bordered lines as ordinary text and losing every
duration they carry. The continuation a wrapped line leaves behind repeats the
border plainly, so removing colour first is also what keeps a coloured line
and its continuation one line.

Rejoining happens only inside a bordered region, because wrapping is a
consequence of the border: the plain shape a CI run retains is passed through
unchanged rather than being heuristically reflowed.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import dataclasses
import re

__all__ = ["LogLine", "duration_seconds", "read_log_lines"]

# Molecule's border: an indent, the box vertical and the space that separates
# it from the payload. The border is written dim, so a run that rendered colour
# puts escapes on both sides of the vertical -- and a payload with a colour of
# its own puts another in front of them. Colour is therefore removed before
# the border is recognised rather than after: what survives is the one shape
# both environments draw, and a wrapped continuation, which repeats the border
# plainly and indents by two further spaces, then reads as a continuation of
# the coloured line it belongs to.
BORDER = r"^[ \t]*│ ?"
BORDER_PREFIX = re.compile(BORDER)
BORDER_CONTINUATION = re.compile(r"^[ \t]*│ {3,}")
# ANSI sequences survive into a log whenever colour was on for the run.
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@dataclasses.dataclass(frozen=True, slots=True)
class LogLine:
    """One logical line of a retained log.

    Attributes
    ----------
    text
        The line with colour removed, the border prefix stripped, and any
        wrapped continuation rejoined.
    index
        Zero-based position in the log, which keeps a line addressable even
        after its text has been joined with the line after it.
    """

    text: str
    index: int


# The callback writes `h:mm:ss.mmm`, but the reader runs over logs a gate may
# have left part-written, so a field wider than a plausible duration is read as
# unmeasured rather than converted. Python's `int` refuses a run of digits past
# its conversion limit (4,300 by default) by raising, and the reader must not
# turn a strange log into a reporting failure: the summary exists to describe a
# gate that has already failed, so it is the one place that must not fail too.
MAX_DURATION_DIGITS = 12
# The callback's own format, `h:mm:ss.mmm`: two colons separate three fields.
DURATION_FIELD_COUNT = 3


def duration_seconds(value: str) -> float | None:
    """Return one ``h:mm:ss.mmm`` duration as seconds.

    A field the callback could not have written -- too many digits to convert,
    or not digits at all -- yields ``None`` rather than raising, because the
    reader's contract is that any text reads as a reading.

    Returns
    -------
    float | None
        The duration in seconds, or ``None`` when the text is not one.
    """
    fields = value.split(":")
    if len(fields) != DURATION_FIELD_COUNT or any(
        len(field) > MAX_DURATION_DIGITS for field in fields
    ):
        return None
    try:
        hours, minutes, remainder = fields
        return int(hours) * 3600 + int(minutes) * 60 + float(remainder)
    except ValueError:
        return None


def _unwrapped(previous: str, continuation: str) -> str:
    """Return a wrapped line and its continuation as one line.

    Molecule wraps at a space and drops that space, so the two halves are
    rejoined with one.

    Returns
    -------
    str
        The rejoined line.
    """
    return f"{previous.rstrip()} {continuation.strip()}"


def read_log_lines(text: str) -> tuple[LogLine, ...]:
    """Return a retained log as unbordered, unwrapped logical lines.

    Colour is removed, Molecule's border prefix is stripped, and a wrapped
    continuation is rejoined to the line it continues. Rejoining happens only
    inside a bordered region: wrapping is a consequence of the border, so the
    plain shape a CI run retains is passed through unchanged rather than being
    heuristically reflowed.

    Parameters
    ----------
    text
        The retained log exactly as the scheduler wrote it.

    Returns
    -------
    tuple[LogLine, ...]
        One entry per logical line, each keeping its position in the log.
    """
    lines: list[LogLine] = []
    open_border: str | None = None
    for index, raw in enumerate(text.splitlines()):
        # Colour first: what the line is made of has to be settled before what
        # it says can be, because the escapes sit between the border's glyph
        # and its space.
        line = ANSI_ESCAPE.sub("", raw).rstrip()
        if (border := BORDER_PREFIX.match(line)) is None:
            open_border = None
            lines.append(LogLine(line, index))
            continue
        text_of = line[border.end() :]
        # A bordered run's own prefix is what its continuations repeat, so the
        # run already open is recognised by the prefix this line carries. A
        # line with any other prefix -- including another scenario's box --
        # opens a run of its own rather than extending this one. A closed run
        # needs no separate test: the border matched above, so the prefix is a
        # string, and a string never equals the ``None`` a closed run holds.
        prefix = line[: border.end()]
        if prefix == open_border and BORDER_CONTINUATION.match(line):
            lines[-1] = LogLine(_unwrapped(lines[-1].text, text_of), lines[-1].index)
            continue
        open_border = prefix
        lines.append(LogLine(text_of, index))
    return tuple(lines)
