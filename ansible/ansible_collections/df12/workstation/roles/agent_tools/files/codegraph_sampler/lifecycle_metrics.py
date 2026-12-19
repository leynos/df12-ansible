"""The engine lifecycle metric families.

Counters come from the persisted state and are always present once the
sampler has run, with every label value of their fixed vocabulary declared
from the start. Gauges come from systemd and are omitted, never zeroed, when
systemd could not be read.
"""

from __future__ import annotations

import typing as typ

from . import lifecycle
from .exposition import Family, Meta, Sample, gauge, labelled
from .unit_properties import ACTIVE_STATES

if typ.TYPE_CHECKING:
    from .state import State
    from .unit_properties import Lifecycle


class CounterSpec(typ.NamedTuple):
    """One persisted counter and the label vocabulary it is exposed over."""

    family: str
    meta: Meta
    label: str
    values: tuple[str, ...]


COUNTER_SPECS = (
    CounterSpec(
        "transitions",
        Meta(
            "codegraph_engine_state_transitions_total",
            "counter",
            "Engine unit state transitions seen in the journal.",
        ),
        "transition",
        lifecycle.TRANSITIONS,
    ),
    CounterSpec(
        "restarts",
        Meta(
            "codegraph_engine_restarts_total",
            "counter",
            "Engine starts by attributed reason; other includes boot and operator.",
        ),
        "reason",
        lifecycle.RESTART_REASONS,
    ),
    CounterSpec(
        "failures",
        Meta(
            "codegraph_engine_failures_total",
            "counter",
            "Engine unit failures by systemd result.",
        ),
        "result",
        lifecycle.FAILURE_RESULTS,
    ),
    CounterSpec(
        "probe_runs",
        Meta(
            "codegraph_engine_liveness_runs_total",
            "counter",
            "Liveness check runs by outcome.",
        ),
        "outcome",
        lifecycle.PROBE_OUTCOMES,
    ),
    CounterSpec(
        "probe_failures",
        Meta(
            "codegraph_engine_probe_failures_total",
            "counter",
            "Runtime probe failures by bounded category.",
        ),
        "category",
        lifecycle.PROBE_FAILURES,
    ),
    CounterSpec(
        "probe_skips",
        Meta(
            "codegraph_engine_liveness_skips_total",
            "counter",
            "Liveness runs that did not judge the engine, by reason.",
        ),
        "reason",
        lifecycle.PROBE_SKIPS,
    ),
)


def counters(state: State) -> list[Family]:
    """Build the lifecycle counters from the persisted state.

    Returns
    -------
    list[Family]
        The counter families, each over its whole fixed vocabulary.
    """
    families = [
        labelled(
            spec.meta,
            spec.label,
            {value: state.value(spec.family, value) for value in spec.values},
        )
        for spec in COUNTER_SPECS
    ]
    families.append(
        Family(
            "codegraph_engine_starts_total",
            "counter",
            "Starts of the CodeGraph engine unit seen in the journal.",
            (Sample(state.value("starts")),),
        )
    )
    return families


def _unit_gauges(unit: Lifecycle | None, entered_at: float | None) -> list[Family]:
    """Build the gauges systemd supplies.

    Returns
    -------
    list[Family]
        Only the gauges whose property systemd reported.
    """
    if unit is None:
        return []
    families: list[Family] = []
    if unit.active_state is not None:
        families.extend([
            gauge(
                "codegraph_engine_active",
                "1 when the engine unit's ActiveState is active.",
                int(unit.active_state == "active"),
            ),
            labelled(
                Meta(
                    "codegraph_engine_state",
                    "gauge",
                    "One-hot ActiveState of the engine unit.",
                ),
                "state",
                {
                    name: int(name == unit.active_state)
                    for name in sorted(ACTIVE_STATES)
                },
            ),
        ])
    if unit.restarts is not None:
        families.append(
            gauge(
                "codegraph_engine_systemd_restarts",
                "systemd NRestarts for the current start; a manual restart resets it.",
                unit.restarts,
            )
        )
    if entered_at is not None:
        families.append(
            gauge(
                "codegraph_engine_active_enter_timestamp_seconds",
                "Unix time the engine unit last became active.",
                entered_at,
            )
        )
    return families


def gauges(
    state: State, unit: Lifecycle | None, clocks: tuple[float, float]
) -> list[Family]:
    """Build the lifecycle gauges.

    Parameters
    ----------
    state : State
        Supplies the liveness check's last-run stamps.
    unit : Lifecycle | None
        The engine unit's properties; ``None`` when systemd was unreadable.
    clocks : tuple[float, float]
        Wall-clock seconds and ``CLOCK_MONOTONIC`` seconds read together, to
        convert the unit's monotonic start time into Unix time.

    Returns
    -------
    list[Family]
        The gauge families that could be measured.
    """
    wall, monotonic = clocks
    started = None if unit is None else unit.active_enter_monotonic_seconds
    entered = None if started is None else wall - (monotonic - started)
    families = _unit_gauges(unit, entered)
    for stamp, name, help_text in (
        (
            "last_probe_run",
            "codegraph_engine_liveness_last_run_timestamp_seconds",
            "Journal time of the liveness check's latest probe record.",
        ),
        (
            "last_healthy",
            "codegraph_engine_liveness_last_healthy_timestamp_seconds",
            "Journal time of the liveness check's latest healthy probe.",
        ),
    ):
        if stamp in state.stamps:
            families.append(gauge(name, help_text, state.stamps[stamp]))
    return families
