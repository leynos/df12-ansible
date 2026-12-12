"""The restart history file that bounds how often the liveness check restarts.

The history records each restart's wall-clock time in the service's state
directory, so the budget survives reboots and service restarts alike. This
module is the file adapter only: it translates content and I/O failures into
the :class:`~codegraph_liveness.policy.HistoryProblem` vocabulary, and
:mod:`codegraph_liveness.policy` decides which recorded restarts still count.
"""

from __future__ import annotations

import json
import math
import typing as typ

from .policy import HistoryProblem, HistoryRead

if typ.TYPE_CHECKING:
    import pathlib


def load_history(path: pathlib.Path) -> HistoryRead:
    """Read the restart history at ``path``.

    Returns
    -------
    HistoryRead
        The recorded restart times. An absent file is an empty history, as on
        a host that has never restarted the engine. Content that is not UTF-8
        JSON holding a ``restarts`` list, or a list with a number that is not
        a finite timestamp, is ``DAMAGED``; a file that cannot be read is
        ``UNREADABLE``. Other non-numeric entries are dropped.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return HistoryRead([], None)
    except UnicodeDecodeError:
        return HistoryRead([], HistoryProblem.DAMAGED)
    except OSError:
        return HistoryRead([], HistoryProblem.UNREADABLE)
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return HistoryRead([], HistoryProblem.DAMAGED)
    restarts = document.get("restarts") if isinstance(document, dict) else None
    stamps = _timestamps(restarts) if isinstance(restarts, list) else None
    if stamps is None:
        return HistoryRead([], HistoryProblem.DAMAGED)
    return HistoryRead(stamps, None)


def _timestamps(entries: list[object]) -> list[float] | None:
    """Convert the numeric entries to timestamps.

    Returns
    -------
    list[float] | None
        The numeric entries as floats, or ``None`` if any is not finite.
    """
    numbers = [
        entry
        for entry in entries
        if isinstance(entry, int | float) and not isinstance(entry, bool)
    ]
    try:
        stamps = [float(number) for number in numbers]
    except OverflowError:
        return None
    return stamps if all(math.isfinite(stamp) for stamp in stamps) else None


def save_history(path: pathlib.Path, history: list[float]) -> bool:
    """Replace the restart history at ``path`` atomically.

    Returns
    -------
    bool
        Whether the history was written. A failure leaves any previous file
        in place.
    """
    staging = path.with_suffix(".tmp")
    try:
        staging.write_text(json.dumps({"restarts": history}), encoding="utf-8")
        staging.replace(path)
    except OSError:
        return False
    return True


class FileHistory:
    """The restart history kept in the service's state directory."""

    def __init__(self, path: pathlib.Path) -> None:
        """Keep the history at ``path``."""
        self.path = path

    def load(self) -> HistoryRead:
        """Read the history, as :func:`load_history` does.

        Returns
        -------
        HistoryRead
            The recorded restarts and any problem reading them.
        """
        return load_history(self.path)

    def save(self, history: list[float]) -> bool:
        """Write the history, as :func:`save_history` does.

        Returns
        -------
        bool
            Whether the history was written.
        """
        return save_history(self.path, history)
