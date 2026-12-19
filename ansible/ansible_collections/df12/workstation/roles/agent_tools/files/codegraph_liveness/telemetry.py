"""The liveness check's structured telemetry records.

The journal line :func:`codegraph_liveness.systemd.outcome_line` writes stays
the operator's diagnostic. This module adds the restricted, schema-checked
records the metrics sampler reads: one ``engine_probe`` record per run and one
``engine_restart`` record just before a restart is issued. Both are
best-effort and never change what the check decides or its exit status.
"""

from __future__ import annotations

import importlib
import typing as typ

from .check import Outcome, OutcomeKind
from .exchange import (
    DISCONNECTED,
    INITIALIZE_TIMEOUT,
    INVALID_RESPONSE,
    SOCKET_UNAVAILABLE,
)
from .policy import HistoryProblem

if typ.TYPE_CHECKING:
    from codegraph_telemetry.journal import Emitter

SOURCE = "liveness"
_FAILURE_TOKENS = {
    SOCKET_UNAVAILABLE: "socket_unavailable",
    INITIALIZE_TIMEOUT: "initialize_timeout",
    DISCONNECTED: "disconnected",
    INVALID_RESPONSE: "invalid_response",
}
_FAILING_KINDS = frozenset({
    OutcomeKind.RESTARTED,
    OutcomeKind.RESTART_SUPPRESSED,
    OutcomeKind.RESTART_FAILED,
})


def system_emitter() -> Emitter | None:
    """Build the journal emitter, or ``None`` if the package is not installed.

    Returns
    -------
    Emitter | None
        An emitter on the journal socket, or ``None`` so that a partial
        install degrades to the existing journal line alone.
    """
    try:
        journal = importlib.import_module("codegraph_telemetry.journal")
    except ImportError:
        return None
    return journal.Emitter()


def _history_token(outcome: Outcome) -> str:
    """Summarize the restart history's health as one token.

    Returns
    -------
    str
        ``unwritable`` beats a read problem, which beats ``ok``.
    """
    if not outcome.is_history_written:
        return "unwritable"
    if outcome.history_problem is HistoryProblem.DAMAGED:
        return "damaged"
    if outcome.history_problem is HistoryProblem.UNREADABLE:
        return "unreadable"
    return "ok"


def probe_fields(outcome: Outcome) -> dict[str, object]:
    """Translate one outcome into the ``engine_probe`` record's fields.

    Parameters
    ----------
    outcome : Outcome
        What the run concluded.

    Returns
    -------
    dict[str, object]
        Lower-case schema field names mapped to values. A failure category
        outside the fixed vocabulary becomes ``other``; fields that do not
        apply to the outcome are left out.
    """
    fields: dict[str, object] = {
        "outcome": outcome.kind.name.lower(),
        "history": _history_token(outcome),
        "attempt": outcome.attempt,
        "attempts": outcome.attempts,
        "restarts_in_window": outcome.restarts_in_window,
    }
    if outcome.skip_reason is not None:
        fields["skip_reason"] = outcome.skip_reason.name.lower()
    if outcome.kind in _FAILING_KINDS:
        fields["probe_failure"] = _FAILURE_TOKENS.get(outcome.failure or "", "other")
    if outcome.elapsed_ms is not None:
        fields["elapsed_seconds"] = outcome.elapsed_ms / 1000
    return {name: value for name, value in fields.items() if value is not None}


def record_outcome(emitter: Emitter | None, outcome: Outcome) -> None:
    """Emit the run's ``engine_probe`` record."""
    if emitter is not None:
        emitter.emit(SOURCE, "engine_probe", **probe_fields(outcome))


def announce_restart(emitter: Emitter | None) -> None:
    """Emit the ``engine_restart`` record that precedes a restart."""
    if emitter is not None:
        emitter.emit(
            SOURCE,
            "engine_restart",
            restart_reason="liveness_check",
            restart_action="restart",
        )
