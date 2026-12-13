"""Metric families for the launcher and the storage migration phases.

Counters come from the persisted state and are declared over their whole fixed
vocabulary. Phase durations are a count and a sum, so a rate of one over the
other is the mean phase time, plus the latest observed duration as a gauge.
"""

from __future__ import annotations

import typing as typ

from . import launcher_records
from .exposition import Family, Meta, Sample, labelled

if typ.TYPE_CHECKING:
    from .state import State

_MS_PER_SECOND = 1000


def counters(state: State) -> list[Family]:
    """Build the launcher and phase counters.

    Returns
    -------
    list[Family]
        Each counter over its whole fixed vocabulary.
    """
    return [
        labelled(
            Meta(
                "codegraph_launcher_launches_total",
                "counter",
                "Managed launcher launches by result; self-reported by the owner.",
            ),
            "result",
            {r: state.value("launches", r) for r in launcher_records.LAUNCH_RESULTS},
        ),
        labelled(
            Meta(
                "codegraph_launcher_refusals_total",
                "counter",
                "Managed launcher refusals by fixed diagnostic category.",
            ),
            "category",
            {
                c: state.value("refusals", c)
                for c in launcher_records.LAUNCHER_CATEGORIES
            },
        ),
        Family(
            "codegraph_launcher_disconnects_total",
            "counter",
            "Attached launcher sessions that lost the engine connection.",
            (Sample(state.value("disconnects")),),
        ),
        labelled(
            Meta(
                "codegraph_phase_runs_total",
                "counter",
                "Timed launcher and storage migration phases observed.",
            ),
            "phase",
            {p: state.value("phase_count", p) for p in launcher_records.PHASES},
        ),
        labelled(
            Meta(
                "codegraph_phase_seconds_total",
                "counter",
                "Seconds spent in timed phases; includes phases that ended in refusal.",
            ),
            "phase",
            {
                p: state.value("phase_ms", p) / _MS_PER_SECOND
                for p in launcher_records.PHASES
            },
        ),
    ]


def gauges(state: State) -> list[Family]:
    """Build the latest-duration gauge for each phase that has been observed.

    Returns
    -------
    list[Family]
        Zero or one family.
    """
    seen = {
        phase: state.stamps[launcher_records.last_stamp(phase)]
        for phase in launcher_records.PHASES
        if launcher_records.last_stamp(phase) in state.stamps
    }
    if not seen:
        return []
    return [
        labelled(
            Meta(
                "codegraph_phase_last_seconds",
                "gauge",
                "Duration of the latest observed run of each timed phase.",
            ),
            "phase",
            seen,
        )
    ]
