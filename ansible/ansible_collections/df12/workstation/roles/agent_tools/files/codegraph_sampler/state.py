"""The sampler's persistent state: counters, the journal cursor, stamps.

Prometheus counters must not go backwards, and a sampler run is a fresh
process, so each counter lives here between runs. The state file sits in the
service's ``StateDirectory=`` and so survives reboots. A damaged file starts
the counters again from zero, which Prometheus reads as an ordinary counter
reset, and the run reports ``state_reset`` so the operator can see it happened.
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import typing as typ

if typ.TYPE_CHECKING:
    import pathlib

VERSION = 1
COUNTER_CAP = 10**12


@dataclasses.dataclass(slots=True)
class Pending:
    """The latest unattributed cause of an engine start."""

    reason: str
    at: float


@dataclasses.dataclass(slots=True)
class State:
    """Everything the sampler carries from one run to the next."""

    cursor: str | None = None
    counters: dict[str, dict[str, int]] = dataclasses.field(default_factory=dict)
    stamps: dict[str, float] = dataclasses.field(default_factory=dict)
    pending: Pending | None = None

    def increment(self, family: str, label: str = "", amount: int = 1) -> None:
        """Add to one counter, saturating at the schema's numeric cap."""
        series = self.counters.setdefault(family, {})
        series[label] = min(series.get(label, 0) + amount, COUNTER_CAP)

    def value(self, family: str, label: str = "") -> int:
        """Return one counter, zero when it has never been incremented.

        Returns
        -------
        int
            The accumulated count.
        """
        return self.counters.get(family, {}).get(label, 0)


class Loaded(typ.NamedTuple):
    """A state read, and whether it had to be discarded."""

    state: State
    is_reset: bool


def _is_integer(value: object) -> bool:
    """Report whether ``value`` is an integer other than a boolean.

    Returns
    -------
    bool
        The verdict.
    """
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    """Report whether ``value`` is a number other than a boolean.

    Returns
    -------
    bool
        The verdict.
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_count(value: object) -> bool:
    """Report whether ``value`` is a counter value within the cap.

    Returns
    -------
    bool
        The verdict.
    """
    return _is_integer(value) and 0 <= typ.cast("int", value) <= COUNTER_CAP


def _valid_series(series: object) -> bool:
    """Report whether ``series`` maps label text to counter values.

    Returns
    -------
    bool
        The verdict.
    """
    if not isinstance(series, dict):
        return False
    return all(
        isinstance(label, str) and _is_count(count) for label, count in series.items()
    )


def _valid_counters(raw: object) -> dict[str, dict[str, int]] | None:
    """Validate the counters mapping.

    Returns
    -------
    dict[str, dict[str, int]] | None
        The counters, or ``None`` if any entry is not a bounded integer.
    """
    if not isinstance(raw, dict):
        return None
    if not all(isinstance(f, str) and _valid_series(s) for f, s in raw.items()):
        return None
    return {family: dict(series) for family, series in raw.items()}


def _finite_float(value: object) -> float | None:
    """Convert a JSON number to a float, refusing what is not finite.

    A JSON integer beyond the float range raises ``OverflowError`` on
    conversion; that is damage like any other, not a crash.

    Returns
    -------
    float | None
        The finite float, or ``None`` for a boolean, a non-number, an
        overflow, ``inf`` or ``nan``.
    """
    if not _is_number(value):
        return None
    try:
        number = float(typ.cast("float", value))
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _valid_stamps(raw: object) -> dict[str, float] | None:
    """Validate the stamps mapping.

    Returns
    -------
    dict[str, float] | None
        The stamps, or ``None`` if any is not a finite number.
    """
    if not isinstance(raw, dict):
        return None
    stamps = {name: _finite_float(stamp) for name, stamp in raw.items()}
    if not all(isinstance(name, str) for name in stamps):
        return None
    if any(stamp is None for stamp in stamps.values()):
        return None
    return typ.cast("dict[str, float]", stamps)


def _valid_pending(raw: object) -> Pending | None:
    """Validate the pending cause.

    Returns
    -------
    Pending | None
        The cause, or ``None`` if ``raw`` is not a reason and a finite time.
    """
    if not isinstance(raw, dict):
        return None
    reason, at = raw.get("reason"), _finite_float(raw.get("at"))
    if not isinstance(reason, str) or at is None:
        return None
    return Pending(reason, at)


_INVALID: typ.Final = object()


def _valid_cursor(raw: object) -> object:
    """Validate the journal cursor, which may be absent.

    Returns
    -------
    object
        The cursor text or ``None``, or ``_INVALID`` for any other type.
    """
    return raw if raw is None or isinstance(raw, str) else _INVALID


def _valid_optional_pending(raw: object) -> object:
    """Validate the pending cause, which may be absent.

    Returns
    -------
    object
        The cause or ``None``, or ``_INVALID`` for a malformed cause.
    """
    if raw is None:
        return None
    pending = _valid_pending(raw)
    return _INVALID if pending is None else pending


def _from_document(document: object) -> State | None:
    """Build a state from parsed JSON.

    Returns
    -------
    State | None
        The state, or ``None`` if the document is not a version-1 state.
    """
    if not isinstance(document, dict) or document.get("version") != VERSION:
        return None
    counters = _valid_counters(document.get("counters"))
    stamps = _valid_stamps(document.get("stamps"))
    if counters is None or stamps is None:
        return None
    cursor = _valid_cursor(document.get("cursor"))
    pending = _valid_optional_pending(document.get("pending"))
    if cursor is _INVALID or pending is _INVALID:
        return None
    return State(
        typ.cast("str | None", cursor),
        counters,
        stamps,
        typ.cast("Pending | None", pending),
    )


def load(path: pathlib.Path) -> Loaded:
    """Read the state at ``path``.

    Returns
    -------
    Loaded
        The state. An absent file is a fresh state, as on a first run; a file
        that is unreadable or not a valid state is replaced by a fresh state
        and reported as a reset.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Loaded(State(), is_reset=False)
    except (OSError, UnicodeDecodeError):
        return Loaded(State(), is_reset=True)
    try:
        state = _from_document(json.loads(text))
    except (ValueError, RecursionError):
        state = None
    if state is None:
        return Loaded(State(), is_reset=True)
    return Loaded(state, is_reset=False)


def save(path: pathlib.Path, state: State) -> None:
    """Write ``state`` atomically, so a crash never leaves half a file."""
    document = {
        "version": VERSION,
        "cursor": state.cursor,
        "counters": state.counters,
        "stamps": state.stamps,
        "pending": None
        if state.pending is None
        else {"reason": state.pending.reason, "at": state.pending.at},
    }
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(document, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
