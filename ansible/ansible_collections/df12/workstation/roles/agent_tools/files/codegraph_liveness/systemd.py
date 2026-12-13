"""The systemd side of the liveness check: the engine unit and the journal.

:class:`SystemdEngine` translates ``systemctl`` into the decision's
:class:`~codegraph_liveness.check.EngineState` and restart result, so the
decision never sees an argument vector or a ``key=value`` property line.
:func:`outcome_line` renders the decision's
:class:`~codegraph_liveness.check.Outcome` as the journal's fixed
``outcome=... key=value`` vocabulary, and :func:`journal` writes it: a oneshot
service's standard output is its journal stream.
"""

from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import typing as typ

from .check import EngineState, Outcome, OutcomeKind, SkipReason
from .policy import HistoryProblem

if typ.TYPE_CHECKING:
    import collections.abc as cabc

RESTART_TIMEOUT_SECONDS = 300
USEC_PER_SECOND = 1_000_000


class Runner(typ.Protocol):
    """The process boundary, injectable so the translation can be tested."""

    def __call__(self, argv: cabc.Sequence[str]) -> subprocess.CompletedProcess[str]:
        """Run one argument vector and return its completed process."""


def run_command(argv: cabc.Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run one fixed argument vector without a shell.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The completed process, whose status is never raised as an error.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - explicit argv, never a shell.
        argv, capture_output=True, text=True, check=False
    )


_OUTCOME_NAMES = {
    OutcomeKind.HEALTHY: "healthy",
    OutcomeKind.SKIPPED: "skipped",
    OutcomeKind.RESTARTED: "restarted",
    OutcomeKind.RESTART_SUPPRESSED: "restart-suppressed",
    OutcomeKind.RESTART_FAILED: "restart-failed",
}
_SKIP_REASON_NAMES = {
    SkipReason.STATE_UNAVAILABLE: "state-unavailable",
    SkipReason.ENGINE_INACTIVE: "engine-inactive",
    SkipReason.ENGINE_RESTARTED: "engine-restarted",
    SkipReason.STARTUP_GRACE: "startup-grace",
}
_HISTORY_PROBLEM_NAMES = {
    HistoryProblem.DAMAGED: "damaged",
    HistoryProblem.UNREADABLE: "unreadable",
}


def outcome_line(outcome: Outcome) -> str:
    """Render one outcome as the journal line operators read.

    Fields that do not apply are left out. A failed history write is reported
    as ``history=unwritable``, with any read problem moved to ``history_read``.

    Returns
    -------
    str
        ``outcome=<kind>`` followed by each applicable field as ``key=value``.

    Examples
    --------
    >>> from codegraph_liveness.check import Outcome, OutcomeKind, SkipReason
    >>> outcome_line(Outcome(OutcomeKind.SKIPPED, SkipReason.STARTUP_GRACE))
    'outcome=skipped reason=startup-grace'
    """
    read_problem = (
        None
        if outcome.history_problem is None
        else _HISTORY_PROBLEM_NAMES[outcome.history_problem]
    )
    skip_reason = (
        None if outcome.skip_reason is None else _SKIP_REASON_NAMES[outcome.skip_reason]
    )
    fields = {
        "reason": outcome.failure if skip_reason is None else skip_reason,
        "attempt": outcome.attempt,
        "attempts": outcome.attempts,
        "restarts_in_window": outcome.restarts_in_window,
        "elapsed_ms": outcome.elapsed_ms,
        "history": read_problem if outcome.is_history_written else "unwritable",
        "history_read": None if outcome.is_history_written else read_problem,
    }
    details = "".join(
        f" {key}={value}" for key, value in fields.items() if value is not None
    )
    return f"outcome={_OUTCOME_NAMES[outcome.kind]}{details}"


def journal(line: str) -> None:
    """Write one outcome line to the service's journal stream."""
    print(line, flush=True)


class SystemdEngine:
    """The engine's system unit, read and restarted through ``systemctl``."""

    def __init__(
        self,
        unit: str,
        runner: Runner,
        monotonic: cabc.Callable[[], float],
        announce_restart: cabc.Callable[[], None] = lambda: None,
    ) -> None:
        """Watch ``unit``, measuring uptime on the ``CLOCK_MONOTONIC`` reader.

        ``announce_restart`` runs just before a restart is issued, so the
        journal holds the cause before systemd's own record of the restart.
        """
        self.unit = unit
        self._runner = runner
        self._monotonic = monotonic
        self._announce_restart = announce_restart

    def state(self) -> EngineState | None:
        """Return the unit's state, or ``None`` if systemd cannot say.

        Returns
        -------
        EngineState | None
            The unit's activity, main PID and uptime, or ``None`` when
            ``systemctl show`` fails or omits a property.
        """
        completed = self._run([
            "systemctl",
            "show",
            self.unit,
            "--property=ActiveState,MainPID,ActiveEnterTimestampMonotonic",
        ])
        if completed is None or completed.returncode != 0:
            return None
        properties = dict(
            line.split("=", 1) for line in completed.stdout.splitlines() if "=" in line
        )
        try:
            main_pid = int(properties["MainPID"])
            entered = int(properties["ActiveEnterTimestampMonotonic"]) / USEC_PER_SECOND
        except (KeyError, ValueError):
            return None
        is_active = properties.get("ActiveState") == "active" and main_pid > 0
        return EngineState(is_active, main_pid, self._monotonic() - entered)

    def restart(self) -> bool:
        """Restart the unit if it is running, bounded so a stuck stop cannot hang.

        ``try-restart`` leaves a unit that an operator stopped after the last
        state reading stopped, where ``restart`` would start it again.

        Returns
        -------
        bool
            Whether ``systemctl try-restart`` completed successfully.
        """
        self._announce_restart()
        completed = self._run([
            "timeout",
            str(RESTART_TIMEOUT_SECONDS),
            "systemctl",
            "try-restart",
            self.unit,
        ])
        return completed is not None and completed.returncode == 0

    def _run(self, argv: list[str]) -> subprocess.CompletedProcess[str] | None:
        """Run ``argv``, or return ``None`` if it could not be started.

        Returns
        -------
        subprocess.CompletedProcess[str] | None
            The completed process, or ``None`` when the tool is missing.
        """
        try:
            return self._runner(argv)
        except OSError:
            return None
