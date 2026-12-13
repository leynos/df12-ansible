"""Read the engine's memory accounting from its cgroup.

systemd names the unit's cgroup (``ControlGroup=``) and the kernel keeps the
accounting in plain files beneath the cgroup mount. This module only observes:
the limits it reports are whatever the unit currently carries, set elsewhere
(site issue 426 owns the engine's ``MemoryHigh=``, ``MemoryMax=`` and swap
limits). A file that cannot be read is absent from the reading, never zero.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

EVENT_NAMES = ("low", "high", "max", "oom", "oom_kill")
LIMIT_NAMES = ("high", "max", "swap_max")
_LIMIT_FILES = {
    "high": "memory.high",
    "max": "memory.max",
    "swap_max": "memory.swap.max",
}
_UNLIMITED = "max"
_MAX_DIGITS = 18


class Memory(typ.NamedTuple):
    """One cgroup memory reading; an absent entry could not be read.

    ``limits`` maps a limit name to its bytes, or to ``None`` when the cgroup
    reports it as unlimited, so an unset limit is never mistaken for zero.
    """

    current: int
    swap_current: int | None
    limits: cabc.Mapping[str, int | None]
    events: cabc.Mapping[str, int]


def resolve(root: pathlib.Path, control_group: str | None) -> pathlib.Path | None:
    """Locate a unit's cgroup directory beneath ``root``.

    Parameters
    ----------
    root : pathlib.Path
        The cgroup v2 mount.
    control_group : str | None
        systemd's ``ControlGroup=`` value, such as
        ``/system.slice/codegraph-engine.service``.

    Returns
    -------
    pathlib.Path | None
        The directory, or ``None`` when the property is empty or is not a
        plain absolute path, so no traversal can leave ``root``.
    """
    if not control_group or not control_group.startswith("/"):
        return None
    parts = control_group[1:].split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return None
    return root.joinpath(*parts)


def _text(path: pathlib.Path) -> str | None:
    """Read one small kernel file.

    Returns
    -------
    str | None
        The stripped text, or ``None`` when it cannot be read.
    """
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None


def _count(text: str | None) -> int | None:
    """Parse a non-negative integer.

    Returns
    -------
    int | None
        The integer, or ``None`` when ``text`` is absent or not digits.
    """
    ok = text is not None and text.isascii() and text.isdigit()
    return int(text) if ok and len(text) <= _MAX_DIGITS else None


def _limit(directory: pathlib.Path, name: str) -> tuple[bool, int | None]:
    """Read one limit file.

    Returns
    -------
    tuple[bool, int | None]
        Whether the file was understood, and the bytes (``None`` when the
        cgroup reports the limit as unlimited).
    """
    text = _text(directory / _LIMIT_FILES[name])
    if text == _UNLIMITED:
        return True, None
    value = _count(text)
    return value is not None, value


def _events(directory: pathlib.Path) -> dict[str, int]:
    """Read ``memory.events``, keeping only the fixed event names.

    Returns
    -------
    dict[str, int]
        The counts the kernel reported for the names this module exposes.
    """
    text = _text(directory / "memory.events") or ""
    found: dict[str, int] = {}
    for line in text.splitlines():
        name, _, raw = line.partition(" ")
        count = _count(raw)
        if name in EVENT_NAMES and count is not None:
            found[name] = count
    return found


def read(directory: pathlib.Path) -> Memory | None:
    """Read the memory accounting of one cgroup.

    Returns
    -------
    Memory | None
        The reading, or ``None`` when ``memory.current`` cannot be read, which
        is what an engine that is not running looks like.
    """
    current = _count(_text(directory / "memory.current"))
    if current is None:
        return None
    limits: dict[str, int | None] = {}
    for name in LIMIT_NAMES:
        understood, value = _limit(directory, name)
        if understood:
            limits[name] = value
    return Memory(
        current,
        _count(_text(directory / "memory.swap.current")),
        limits,
        _events(directory),
    )
