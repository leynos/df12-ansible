"""Count the launcher's and the storage migration's telemetry records.

Launcher records are self-reported by a process in the owner's session and
the sampler trusts them only to the extent that journald attributes them to
the owner's UID. Migration phase records come from the provisioning run as
root. Both reduce to bounded counters and a latest duration per fixed phase.
"""

from __future__ import annotations

import typing as typ

from codegraph_telemetry import schema

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .state import State

LAUNCH_RESULTS = ("attached", "refused")
LAUNCHER_CATEGORIES = tuple(sorted(schema.FIELDS["LAUNCHER_CATEGORY"].tokens))
LAUNCHER_PHASES = ("workspace", "socket", "attach")
STORAGE_PHASES = ("quiesce", "copy", "permissions")
PHASES = (*LAUNCHER_PHASES, *STORAGE_PHASES)
_PHASE_FIELDS = tuple((f"{name}_seconds", name) for name in LAUNCHER_PHASES)
_MS_PER_SECOND = 1000


def last_stamp(phase: str) -> str:
    """Name the state stamp that holds a phase's latest duration.

    Returns
    -------
    str
        The stamp key.
    """
    return f"phase_last.{phase}"


def observe_phase(state: State, phase: str, seconds: float) -> None:
    """Add one timed phase to the counters and keep its latest duration."""
    state.increment("phase_count", phase)
    state.increment("phase_ms", phase, round(seconds * _MS_PER_SECOND))
    state.stamps[last_stamp(phase)] = float(seconds)


def _is_duration(value: object) -> bool:
    """Report whether ``value`` is a decoded duration.

    Returns
    -------
    bool
        The verdict; booleans never qualify.
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def apply_run(state: State, fields: cabc.Mapping[str, str | int | float]) -> bool:
    """Count one ``launcher_run`` record.

    Returns
    -------
    bool
        ``False`` when the record has no recognised result and counted nothing.
    """
    result = fields.get("launch_result")
    if result not in LAUNCH_RESULTS:
        return False
    state.increment("launches", str(result))
    category = fields.get("launcher_category")
    if result == "refused" and category in LAUNCHER_CATEGORIES:
        state.increment("refusals", str(category))
    for name, phase in _PHASE_FIELDS:
        seconds = fields.get(name)
        if _is_duration(seconds):
            observe_phase(state, phase, float(typ.cast("float", seconds)))
    return True


def apply_storage_phase(
    state: State, fields: cabc.Mapping[str, str | int | float]
) -> bool:
    """Count one ``storage_phase`` record.

    Returns
    -------
    bool
        ``False`` when the record has no recognised phase and duration.
    """
    phase = fields.get("storage_phase")
    seconds = fields.get("elapsed_seconds")
    if phase not in STORAGE_PHASES or not _is_duration(seconds):
        return False
    observe_phase(state, str(phase), float(typ.cast("float", seconds)))
    return True
