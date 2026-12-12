"""Restart the CodeGraph engine when it stops answering MCP clients.

``codegraph-engine.service`` carries ``Restart=always``, which recovers an
engine that *exits*. It cannot recover one that stays alive but stops
answering: held at its cgroup's memory throttle, or busy enough that new
sessions starve. On a managed host that state left every agent without
CodeGraph for hours (site issues 420 and 429), and only a restart cleared it.

This command is that restart, behind a bounded check. A systemd timer runs it as
a hardened root ``oneshot`` service. Each run:

1. skips an engine that is not active, or that started within the grace
   period, so a slow cold start or an operator's stop is never fought;
2. attaches a fixed, root-owned probe workspace over the engine socket and
   sends one MCP ``initialize``, exactly as a client's first exchange does;
3. re-reads the unit after every failed attempt, including the last, and
   skips if the engine stopped or was replaced, so only the process that
   failed is ever restarted; and
4. only then restarts the engine, unless the restart history already holds the
   permitted number of restarts within the window, or cannot be written.

This module is the decision only. Every effect it has (the engine unit, the
clocks, the probe and the restart history) is a port on :class:`Boundaries`,
and it returns its result as an :class:`Outcome`.
:mod:`codegraph_liveness.systemd`, :mod:`codegraph_liveness.exchange` and
:mod:`codegraph_liveness.budget` supply the real adapters, and
:mod:`codegraph_liveness.cli` wires them together, writes the outcome to the
journal and maps it to the process exit status.

A restart history that was damaged or unreadable is named in the outcome; it
then counts as empty, because refusing to restart over a corrupt state file
would leave the engine wedged. When the history then cannot be written either,
the outcome says so as well.

The restart budget reads the history, decides and writes it back without a
lock, so it assumes one check at a time. The systemd ``oneshot`` unit provides
that: a start requested while a run is still activating, by the timer or by an
operator, joins that run instead of starting a second one. Running the command
by hand beside the unit bypasses this guarantee.
"""

from __future__ import annotations

import enum
import typing as typ

from .policy import HistoryProblem, HistoryRead, recent_restarts

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class Settings(typ.NamedTuple):
    """The decision's thresholds, rendered by the role into ``ExecStart``."""

    timeout: float
    attempts: int
    retry_delay: float
    startup_grace: float
    max_restarts: int
    restart_window: float


class EngineState(typ.NamedTuple):
    """The engine unit as systemd reports it."""

    is_active: bool
    main_pid: int
    uptime_seconds: float


class Engine(typ.Protocol):
    """The engine's service unit."""

    def state(self) -> EngineState | None:
        """Return the unit's state, or ``None`` when it cannot be read."""

    def restart(self) -> bool:
        """Restart the unit if it is running, and return whether that worked."""


class Clocks(typ.NamedTuple):
    """Time sources, injectable so grace and window arithmetic can be tested.

    ``monotonic`` must read ``CLOCK_MONOTONIC``, the clock systemd reports
    ``ActiveEnterTimestampMonotonic`` in; ``wall`` stamps the restart history,
    which has to survive reboots.
    """

    monotonic: cabc.Callable[[], float]
    wall: cabc.Callable[[], float]
    sleep: cabc.Callable[[float], None]


class Probe(typ.Protocol):
    """One MCP exchange with the engine."""

    def __call__(self, timeout: float) -> str | None:
        """Return ``None`` when the engine answered, else a failure category."""


class HistoryStore(typ.Protocol):
    """Where restart times persist between runs."""

    def load(self) -> HistoryRead:
        """Return the recorded restarts and any problem reading them."""

    def save(self, history: list[float]) -> bool:
        """Replace the recorded restarts and return whether that worked."""


class Boundaries(typ.NamedTuple):
    """Every effect the decision has outside its own arithmetic."""

    engine: Engine
    clocks: Clocks
    probe: Probe
    history: HistoryStore


class OutcomeKind(enum.Enum):
    """What a run concluded about the engine."""

    HEALTHY = enum.auto()
    """The engine answered a probe."""

    SKIPPED = enum.auto()
    """The engine was not judged; :attr:`Outcome.skip_reason` says why."""

    RESTARTED = enum.auto()
    """The engine did not answer and was restarted."""

    RESTART_SUPPRESSED = enum.auto()
    """The engine did not answer, but the window's restart budget is spent."""

    RESTART_FAILED = enum.auto()
    """The engine did not answer, and the restart failed or was not recordable."""


class SkipReason(enum.Enum):
    """Why a run did not judge the engine."""

    STATE_UNAVAILABLE = enum.auto()
    """The unit's state could not be read, so nothing was decided."""

    ENGINE_INACTIVE = enum.auto()
    """The engine is not running, as after an operator's stop."""

    ENGINE_RESTARTED = enum.auto()
    """A different process replaced the one that failed a probe."""

    STARTUP_GRACE = enum.auto()
    """The engine started too recently to be judged."""


class Outcome(typ.NamedTuple):
    """The result of one run, as the domain sees it.

    Only the fields that apply to ``kind`` are set. ``failure`` is the probe's
    failure category; ``attempt`` is the attempt that answered or after which
    the run stopped judging; ``attempts`` is how many failed before a restart
    was considered. ``history_problem`` is why the history read was incomplete,
    and ``is_history_written`` is ``False`` when a needed write failed.
    """

    kind: OutcomeKind
    skip_reason: SkipReason | None = None
    failure: str | None = None
    attempt: int | None = None
    attempts: int | None = None
    restarts_in_window: int | None = None
    elapsed_ms: int | None = None
    history_problem: HistoryProblem | None = None
    is_history_written: bool = True


def _skip_reason(
    state: EngineState | None, baseline_pid: int | None, startup_grace: float
) -> SkipReason | None:
    """Return why this run must not judge the engine.

    The grace period applies only to the first reading. Later readings compare
    against the PID that failed, because a new PID is a different process.

    Returns
    -------
    SkipReason | None
        The skip reason, or ``None`` when the engine may be judged.
    """
    if state is None:
        return SkipReason.STATE_UNAVAILABLE
    if not state.is_active:
        return SkipReason.ENGINE_INACTIVE
    if baseline_pid is not None and state.main_pid != baseline_pid:
        return SkipReason.ENGINE_RESTARTED
    if baseline_pid is None and state.uptime_seconds < startup_grace:
        return SkipReason.STARTUP_GRACE
    return None


class Verdict(typ.NamedTuple):
    """How a run's probe attempts ended.

    Exactly one of ``category`` and ``skip_reason`` is set when the engine did
    not answer; both are ``None`` when it did.
    """

    category: str | None
    skip_reason: SkipReason | None
    attempt: int


def _probe_attempts(
    settings: Settings, baseline_pid: int, boundaries: Boundaries
) -> Verdict:
    """Probe up to the configured attempts, stopping at the first answer.

    The unit is re-read after every failure, the last included: an engine that
    stopped or was replaced during a probe is no longer the process that
    failed, so the run skips rather than restart it.

    Returns
    -------
    Verdict
        The attempt that answered, the last failure category, or the reason
        the run stopped judging the engine.
    """
    category: str | None = None
    for attempt in range(1, settings.attempts + 1):
        if attempt > 1:
            boundaries.clocks.sleep(settings.retry_delay)
        category = boundaries.probe(settings.timeout)
        if category is None:
            return Verdict(None, None, attempt)
        current = boundaries.engine.state()
        reason = _skip_reason(current, baseline_pid, settings.startup_grace)
        if reason is not None:
            return Verdict(None, reason, attempt)
    return Verdict(category, None, settings.attempts)


def _save_moved_stamps(
    recorded: HistoryRead, window_restarts: list[float], now: float, store: HistoryStore
) -> bool:
    """Persist future stamps as ``now``, if there are any.

    :func:`recent_restarts` counts a future stamp as a restart made now.
    Saving it that way starts its window, so once the save succeeds neither a
    backward clock step nor a corrupt stamp holds a spent budget for longer
    than one window of wall-clock time. Until a save succeeds, the future
    stamps stay in force, and a further backward step before the window ends
    re-dates the history and extends it.

    Returns
    -------
    bool
        Whether the history on disk now matches ``window_restarts`` or needed
        no change.
    """
    if not any(stamp > now for stamp in recorded.restarts):
        return True
    return store.save(window_restarts)


def _restart_with_budget(
    settings: Settings, category: str, boundaries: Boundaries
) -> Outcome:
    """Restart the unresponsive engine unless the window's budget is spent.

    Returns
    -------
    Outcome
        A restarted, suppressed or failed restart.
    """
    now = boundaries.clocks.wall()
    recorded = boundaries.history.load()
    history = recent_restarts(recorded.restarts, now, settings.restart_window)
    judged = Outcome(
        OutcomeKind.RESTARTED,
        failure=category,
        attempts=settings.attempts,
        history_problem=recorded.problem,
    )
    if len(history) >= settings.max_restarts:
        is_written = _save_moved_stamps(recorded, history, now, boundaries.history)
        return judged._replace(
            kind=OutcomeKind.RESTART_SUPPRESSED,
            restarts_in_window=len(history),
            is_history_written=is_written,
        )
    # Recorded before the restart, so a restart that fails or hangs still
    # spends budget; otherwise a unit that cannot restart is retried forever.
    # An unrecordable restart is not issued, for the same reason.
    history.append(now)
    if not boundaries.history.save(history):
        return judged._replace(
            kind=OutcomeKind.RESTART_FAILED, is_history_written=False
        )
    if not boundaries.engine.restart():
        return judged._replace(kind=OutcomeKind.RESTART_FAILED)
    return judged._replace(restarts_in_window=len(history))


def run(settings: Settings, boundaries: Boundaries) -> Outcome:
    """Check the engine once and restart it if it has stopped answering.

    Parameters
    ----------
    settings : Settings
        The rendered thresholds.
    boundaries : Boundaries
        The engine unit, clocks, probe and restart history.

    Returns
    -------
    Outcome
        What the run concluded, and what it did about it.
    """
    state = boundaries.engine.state()
    reason = _skip_reason(state, None, settings.startup_grace)
    if state is None or reason is not None:
        return Outcome(OutcomeKind.SKIPPED, skip_reason=reason)
    started = boundaries.clocks.monotonic()
    verdict = _probe_attempts(settings, state.main_pid, boundaries)
    if verdict.skip_reason is not None:
        return Outcome(
            OutcomeKind.SKIPPED,
            skip_reason=verdict.skip_reason,
            attempt=verdict.attempt,
        )
    if verdict.category is None:
        elapsed_ms = round((boundaries.clocks.monotonic() - started) * 1000)
        return Outcome(
            OutcomeKind.HEALTHY, attempt=verdict.attempt, elapsed_ms=elapsed_ms
        )
    return _restart_with_budget(settings, verdict.category, boundaries)
