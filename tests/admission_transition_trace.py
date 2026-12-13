"""Record what each admission transition example did and what it observed.

The trace is the run's durable evidence: one entry per completed example, each
pairing the requested inputs and the model's expectation with the production
run's own host state, boundary probe, observed counts and manager operations.
The pytest plugin reads the same file to require execution evidence, so the
path and reader live here rather than in the suite or the plugin.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import tempfile
import typing as typ

from admission_transition_oracle_operations import operation_names
from admission_transition_state import select_events

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from admission_transition_harness import TransitionSnapshot
    from admission_transition_model import TransitionInput, TransitionObservation


def trace_path() -> pathlib.Path:
    """Return the trace file the Make target selects.

    Returns
    -------
    pathlib.Path
        Absolute trace path.
    """
    configured = os.environ.get("ADMISSION_TRANSITION_TRACE")
    base = (
        pathlib.Path(configured)
        if configured
        else pathlib.Path(tempfile.gettempdir())
        / f"admission-transition-trace-{os.getpid()}.json"
    )
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if worker:
        # Each xdist worker owns one file: the trace is a read-modify-write
        # JSON document, so two workers sharing it would lose entries.
        return base.with_name(f"{base.name}.{worker}")
    return base


def worker_trace_paths(path: pathlib.Path) -> list[pathlib.Path]:
    """Return the per-worker trace files that sit beside the controller's.

    Parameters
    ----------
    path
        The controller's trace path.

    Returns
    -------
    list[pathlib.Path]
        The existing ``<name>.<worker>`` files, in name order.
    """
    return sorted(path.parent.glob(f"{path.name}.*"))


def load_aggregate_trace(path: pathlib.Path) -> dict[str, object]:
    """Read the controller's trace merged with every worker's.

    Parameters
    ----------
    path
        The controller's trace path.

    Returns
    -------
    dict[str, object]
        One trace holding every example and recomputed counts. A serial run has
        no worker files and yields its own trace unchanged.
    """
    merged = load_trace(path)
    examples = list(_examples(merged))
    for worker_path in worker_trace_paths(path):
        examples.extend(_examples(load_trace(worker_path)))
    merged["examples"] = examples
    merged.update(_counts(examples))
    return merged


def load_trace(path: pathlib.Path) -> dict[str, object]:
    """Read the trace, or return an empty mapping when it is absent.

    Parameters
    ----------
    path
        Trace file path.

    Returns
    -------
    dict[str, object]
        Parsed trace, or an empty mapping.
    """
    if not path.exists():
        return {}
    return typ.cast("dict[str, object]", json.loads(path.read_text(encoding="utf-8")))


def snapshot_summary(snapshot: TransitionSnapshot) -> dict[str, object]:
    """Return a trace-safe summary of one production run's observations.

    Parameters
    ----------
    snapshot
        One production run under comparison.

    Returns
    -------
    dict[str, object]
        Host state, boundary probe, observed counts and user-manager operations.
    """
    host = snapshot.host
    return {
        "successful": snapshot.result.is_successful(),
        "config_write_marker": snapshot.config_write_marker,
        "host": {
            "marker": host.marker,
            "legacy_environment": host.legacy_environment,
            "legacy_source": host.legacy_source,
            "installed_revision": host.installed_revision,
            "links_valid": host.links_valid,
            "rendered_slots": host.rendered_slots,
        },
        "install_calls": len(select_events(snapshot.uv_events, kind="install")),
        "restart_attempts": len(
            select_events(snapshot.systemctl_events, argument="restart")
        ),
        "status_attempts": len(snapshot.status_events),
        "operations": sorted(operation_names(snapshot)),
        "event_counts": {
            "runner": len(snapshot.events),
            "uv": len(snapshot.uv_events),
            "systemctl": len(snapshot.systemctl_events),
            "status": len(snapshot.status_events),
            "journal": len(snapshot.journal_events),
        },
    }


def _summary(observed: TransitionObservation) -> dict[str, object]:
    """Return a trace-safe summary of one modelled observation.

    Parameters
    ----------
    observed
        One modelled observation.

    Returns
    -------
    dict[str, object]
        Trace-safe fields.
    """
    return {
        "failed": observed.run_failed,
        "failing_task": observed.failing_task,
        "intent_after": observed.intent_after,
        "legacy_after": [
            observed.legacy_environment_after,
            observed.legacy_source_after,
        ],
        "install_calls": observed.install_calls,
        "restart_attempts": observed.restart_attempts,
        "verification_reached": observed.verification_reached,
        "retirement_attempted": observed.retirement_attempted,
    }


@dataclasses.dataclass(frozen=True, slots=True)
class TraceExample:
    """One completed example to append to the JSON trace.

    Parameters
    ----------
    kind
        ``explicit`` or ``generated``.
    name
        Readable example name.
    transitions
        Requested runs, in order.
    observations
        Each transition's modelled observation.
    productions
        Each run's production snapshot summary.
    """

    kind: str
    name: str
    transitions: cabc.Sequence[TransitionInput]
    observations: cabc.Sequence[TransitionObservation]
    productions: cabc.Sequence[dict[str, object]]

    def entry(self) -> dict[str, object]:
        """Return one trace entry pairing model expectations with production.

        Returns
        -------
        dict[str, object]
            Trace entry with one record per transition.
        """
        return {
            "kind": self.kind,
            "name": self.name,
            "completed": True,
            "transitions": [
                {
                    "input": dataclasses.asdict(request),
                    **_summary(observed),
                    "production": production,
                }
                for request, observed, production in zip(
                    self.transitions,
                    self.observations,
                    self.productions,
                    strict=True,
                )
            ],
        }


def append_trace(trace: TraceExample) -> None:
    """Append one completed example to the JSON trace."""
    _store_trace(trace.entry())


def record_node(node: str) -> None:
    """Append execution evidence for one designated node.

    Parameters
    ----------
    node
        Pytest node id that completed its transitions.
    """
    _store_trace({"kind": "node", "node": node, "completed": True})


def _store_trace(entry: dict[str, object]) -> None:
    """Append one entry and refresh the trace counts.

    Parameters
    ----------
    entry
        Trace entry to append.
    """
    path = trace_path()
    data = load_trace(path)
    examples = _examples(data)
    examples.append(entry)
    data["examples"] = examples
    data.update(_counts(examples))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _counts(examples: list[dict[str, object]]) -> dict[str, int]:
    """Return the counts a trace records alongside its examples.

    Parameters
    ----------
    examples
        Example records.

    Returns
    -------
    dict[str, int]
        ``completed_generated`` and ``transition_count``.
    """
    return {
        "completed_generated": sum(
            example.get("kind") == "generated" and example.get("completed") is True
            for example in examples
        ),
        "transition_count": sum(
            len(typ.cast("list[object]", example.get("transitions", [])))
            for example in examples
        ),
    }


def _examples(data: dict[str, object]) -> list[dict[str, object]]:
    """Return the trace's example list.

    Parameters
    ----------
    data
        Parsed trace.

    Returns
    -------
    list[dict[str, object]]
        Example records.
    """
    return typ.cast("list[dict[str, object]]", data.get("examples", []))
