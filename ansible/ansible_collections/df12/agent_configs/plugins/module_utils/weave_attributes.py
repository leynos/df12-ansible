"""Plan removal of pre-v0.5.1 global Weave activation lines.

The Weave role's historical cleanup removed one exact
``*.<extension> merge=weave`` line per historical extension with a
``lineinfile`` loop. This module utility keeps that decision pure and typed:
the caller supplies the historical, currently enrolled and refused extension
vectors, and receives one immutable plan computed from a single read of the
attributes file.

The matching contract preserves the removed ``lineinfile`` task's observable
behaviour and resolves the one place where its two pinned ansible-core
versions disagreed:

* a line matches only when its text is the whole activation line, including
  the leading ``*.`` and the trailing `` merge=weave``;
* matching is case-sensitive and operates on raw bytes, so a trailing space,
  a ``merge=weave-extra`` driver or a commented-out line never matches;
* an LF or CRLF terminator is not part of the line's text, so either form is
  removed while the rest of the file keeps its own newline convention. This
  deliberately differs from both ``lineinfile`` versions this module
  replaced: ansible-core 2.18 read bytes and left a CRLF activation in place,
  while 2.20 read text and rewrote every line in the file with LF;
* every matching duplicate is removed, while a line for a currently enrolled
  extension that is not refused survives;
* every non-matching line is preserved byte for byte, including comments,
  other drivers, near matches and the file's newline or end-of-file shape.

Ownership policy lives in the role, not here: the vectors are inputs, so the
collection carries no site-specific extension list.
"""

from __future__ import annotations

import dataclasses
import re
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_ACTIVATION_PREFIX = b"*."
_ACTIVATION_SUFFIX = b" merge=weave"
_BARE_EXTENSION = re.compile(r"[A-Za-z0-9_+.-]+\Z", re.ASCII)
_CARRIAGE_RETURN = b"\r"
_NEWLINE = b"\n"


class CleanupResult(typ.TypedDict):
    """Structured module result for a legacy-activation cleanup.

    Attributes
    ----------
    path : str
        Attributes file the module acted on, as the caller addressed it.
    changed : bool
        Whether any obsolete activation line would be removed.
    file_existed : bool
        Whether the addressed file existed when the module ran.
    removed_count : int
        Number of obsolete activation lines in the plan.
    removed_extensions : list[str]
        Extensions whose activation line the plan removes, in historical
        order and without duplicates.
    removable_extensions : list[str]
        The complete removable set the module computed, in historical order
        and without duplicates. Reported even when the file holds none of its
        lines.
    removed_lines : list[str]
        The exact removed lines, decoded with ``backslashreplace`` so a line
        that is not valid UTF-8 remains visible without failing serialization.
    diff : dict[str, str]
        Ansible content diff, present only when the caller requested ``--diff``.
    """

    path: str
    changed: bool
    file_existed: bool
    removed_count: int
    removed_extensions: list[str]
    removable_extensions: list[str]
    removed_lines: list[str]
    diff: typ.NotRequired[dict[str, str]]


@dataclasses.dataclass(frozen=True, slots=True)
class CleanupPlan:
    """The pure outcome of comparing a file's bytes with the removable set.

    Attributes
    ----------
    before : bytes
        The attributes file content the planner read.
    after : bytes
        The content with every obsolete activation line removed.
    removed_lines : tuple[bytes, ...]
        Removed lines in file order, each retaining its original separator.
    removed_extensions : tuple[str, ...]
        Extensions whose activation line was removed, in historical order and
        without duplicates.
    removable_extensions : tuple[str, ...]
        The removable set the plan was computed from.
    """

    before: bytes
    after: bytes
    removed_lines: tuple[bytes, ...]
    removed_extensions: tuple[str, ...]
    removable_extensions: tuple[str, ...]

    @property
    def changed(self) -> bool:
        """Whether the plan removes at least one line.

        Returns
        -------
        bool
            ``True`` when the file content changes.
        """
        return bool(self.removed_lines)


def no_change_plan(removable: cabc.Iterable[str]) -> CleanupPlan:
    """Build the plan for a file the caller chose not to read.

    An empty removable set and a missing file both skip the read, so the
    content is unknown rather than empty. The plan therefore carries empty
    ``before`` and ``after`` bytes that no caller may report as the file's
    content, while still naming the removable set it computed.

    Parameters
    ----------
    removable : Iterable[str]
        The removable extensions, in historical order.

    Returns
    -------
    CleanupPlan
        A unchanged plan with empty content that reports *removable*.

    Examples
    --------
    >>> plan = no_change_plan(["js", "md"])
    >>> plan.changed, plan.removable_extensions
    (False, ('js', 'md'))
    """
    return CleanupPlan(
        before=b"",
        after=b"",
        removed_lines=(),
        removed_extensions=(),
        removable_extensions=tuple(removable),
    )


def validate_historical_extensions(extensions: cabc.Sequence[str]) -> None:
    """Validate historical entries before they are turned into line patterns.

    Historical extensions are matched literally, so each entry must be a bare
    extension that cannot introduce a second line or an ambiguous pattern.
    Enrolled and refused entries are membership sets rather than patterns and
    deliberately are not validated here.

    Parameters
    ----------
    extensions : Sequence[str]
        The historical extension vector supplied by the role.

    Raises
    ------
    ValueError
        If an entry is empty or is not a bare extension made of ASCII letters,
        digits, ``_``, ``+``, ``-`` or ``.``.

    Examples
    --------
    >>> validate_historical_extensions(["ts", "c++", "d.ts"])
    >>> validate_historical_extensions([])
    """
    for extension in extensions:
        if not _BARE_EXTENSION.fullmatch(extension):
            message = (
                f"historical extension {extension!r} must be a bare file "
                "extension such as 'ts', without '*', paths, whitespace or "
                "line breaks"
            )
            raise ValueError(message)


def removable_extensions(
    historical: cabc.Sequence[str],
    enrolled: cabc.Sequence[str],
    refused: cabc.Sequence[str],
) -> tuple[str, ...]:
    """Compute the historical extensions whose activation line must go.

    The predicate is carried over unchanged from the removed ``lineinfile``
    loop: a historical extension is removable when it is not currently
    enrolled, or when it belongs to the refused set even though the requested
    enrolment names it. The second branch is what lets cleanup run before the
    enrolment validation rejects an explicitly forbidden extension.

    Duplicate historical entries collapse to their first occurrence, and the
    historical order is preserved so results and logs stay stable.

    Parameters
    ----------
    historical : Sequence[str]
        Every extension the pre-``v0.5.1`` role enrolled globally.
    enrolled : Sequence[str]
        Extensions the current configuration requests, which may include a
        refused entry because validation runs later.
    refused : Sequence[str]
        Extensions that must never be enrolled user-wide.

    Returns
    -------
    tuple[str, ...]
        The removable extensions in historical order, without duplicates.

    Examples
    --------
    >>> removable_extensions(["ts", "js", "md"], ["ts"], ["md"])
    ('js', 'md')
    """
    enrolled_set = frozenset(enrolled)
    refused_set = frozenset(refused)
    seen: set[str] = set()
    removable: list[str] = []
    for extension in historical:
        if extension in seen:
            continue
        seen.add(extension)
        if extension not in enrolled_set or extension in refused_set:
            removable.append(extension)
    return tuple(removable)


def plan_cleanup(content: bytes, removable: cabc.Sequence[str]) -> CleanupPlan:
    r"""Remove every obsolete activation line from one file's bytes.

    The function reads the content once and performs no I/O. Lines are split
    on ``\n`` only, matching ``open(..., "rb").readlines()`` in the removed
    ``lineinfile`` task, so other bytes are never reinterpreted as line
    boundaries. A matching line keeps its original separator, which preserves
    a missing final newline exactly.

    Parameters
    ----------
    content : bytes
        The attributes file content.
    removable : Sequence[str]
        Extensions whose exact activation line must be removed.

    Returns
    -------
    CleanupPlan
        The before and after bytes together with the removed lines and
        extension attribution.

    Examples
    --------
    >>> plan = plan_cleanup(b"*.js merge=weave\n*.rs merge=weave\n", ["js"])
    >>> plan.after
    b'*.rs merge=weave\n'
    >>> plan.removed_extensions
    ('js',)
    """
    expected = {
        candidate
        for extension in removable
        for candidate in _activation_forms(extension)
    }
    kept: list[bytes] = []
    removed: list[bytes] = []
    for line in _binary_lines(content):
        if line in expected:
            removed.append(line)
        else:
            kept.append(line)
    removed_set = frozenset(removed)
    removed_extensions = tuple(
        extension
        for extension in removable
        if any(form in removed_set for form in _activation_forms(extension))
    )
    return CleanupPlan(
        before=content,
        after=b"".join(kept),
        removed_lines=tuple(removed),
        removed_extensions=removed_extensions,
        removable_extensions=tuple(removable),
    )


def _activation_forms(extension: str) -> tuple[bytes, ...]:
    r"""Return every terminator form of one exact activation line.

    Returns
    -------
    tuple[bytes, ...]
        The line with no terminator, with ``\n`` and with ``\r\n``.
    """
    line = _ACTIVATION_PREFIX + extension.encode("utf-8") + _ACTIVATION_SUFFIX
    return line, line + _NEWLINE, line + _CARRIAGE_RETURN + _NEWLINE


def _binary_lines(content: bytes) -> tuple[bytes, ...]:
    r"""Split *content* the way ``open(..., "rb").readlines()`` does.

    Returns
    -------
    tuple[bytes, ...]
        Lines split on ``\n`` only, each keeping its separator; a final line
        without a newline is returned as-is.
    """
    if not content:
        return ()
    parts = content.split(_NEWLINE)
    lines = [part + _NEWLINE for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return tuple(lines)
