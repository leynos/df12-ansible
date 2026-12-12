"""Read the JSON-line logs the admission transition substitutes append.

Each substitute records one JSON object per invocation. A transition's
observations are therefore taken from what the production tasks actually
invoked, sliced by the line counts captured before the transition began.
"""

from __future__ import annotations

import json
import typing as typ

if typ.TYPE_CHECKING:
    import pathlib


def line_count(path: pathlib.Path) -> int:
    """Count the complete lines in a log file.

    Parameters
    ----------
    path
        Log file path.

    Returns
    -------
    int
        Line count, zero when the file is absent.
    """
    if not path.exists():
        return 0
    return len(path.read_text(encoding="utf-8").splitlines())


def read_events(path: pathlib.Path, offset: int) -> list[dict[str, object]]:
    """Parse JSON-line events, skipping ``offset`` earlier lines.

    Parameters
    ----------
    path
        Log file path.
    offset
        Number of earlier lines to skip.

    Returns
    -------
    list[dict[str, object]]
        Parsed mappings in file order.
    """
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[offset:]
    return [typ.cast("dict[str, object]", json.loads(line)) for line in lines]
