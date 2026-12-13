"""The sampler's own health metrics.

A textfile collector attaches no sample time, so a sampler that stops running
leaves its last values looking current. These families make the sampler's own
state visible: when it last ran, whether every section it needs was measured,
whether it is behind on the journal, and what it refused to count.
"""

from __future__ import annotations

import typing as typ

from . import lifecycle
from .exposition import Family, Meta, gauge, labelled

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .state import State

SECTION_SYSTEMD = "systemd"
SECTION_JOURNAL = "journal"
SECTION_CGROUP = "cgroup"
SECTION_INOTIFY = "inotify"
SECTION_STORAGE = "storage"


class RunFacts(typ.NamedTuple):
    """What one run learned about its own measurements."""

    now: float
    duration_seconds: float
    sections: cabc.Mapping[str, bool]
    has_backlog: bool
    is_state_reset: bool


def is_complete(facts: RunFacts) -> bool:
    """Decide whether every section was measured and nothing is pending.

    Returns
    -------
    bool
        ``True`` only when each section was available and the journal was
        read to its end.
    """
    return all(facts.sections.values()) and not facts.has_backlog


def families(state: State, facts: RunFacts, schema_version: int) -> list[Family]:
    """Build the sampler's health families.

    Returns
    -------
    list[Family]
        The health gauges and the rejected-record counter.
    """
    return [
        gauge(
            "codegraph_telemetry_schema_version",
            "Version of the CodeGraph telemetry schema this sampler reads.",
            schema_version,
        ),
        gauge(
            "codegraph_telemetry_last_run_timestamp_seconds",
            "Unix time this sampler run finished measuring.",
            facts.now,
        ),
        gauge(
            "codegraph_telemetry_run_duration_seconds",
            "Seconds this sampler run spent measuring.",
            facts.duration_seconds,
        ),
        gauge(
            "codegraph_telemetry_complete",
            "1 when every section was measured and the journal was read to its end.",
            int(is_complete(facts)),
        ),
        labelled(
            Meta(
                "codegraph_telemetry_section_available",
                "gauge",
                "1 when the named section was measured in this run.",
            ),
            "section",
            {name: int(ok) for name, ok in facts.sections.items()},
        ),
        gauge(
            "codegraph_telemetry_journal_backlog",
            "1 when the run stopped at its bound with journal entries unread.",
            int(facts.has_backlog),
        ),
        gauge(
            "codegraph_telemetry_state_reset",
            "1 when the persisted counters were damaged and restarted from zero.",
            int(facts.is_state_reset),
        ),
        labelled(
            Meta(
                "codegraph_telemetry_records_rejected_total",
                "counter",
                "Journal entries not counted, by reason.",
            ),
            "reason",
            {r: state.value("rejected", r) for r in lifecycle.REJECTIONS},
        ),
    ]
