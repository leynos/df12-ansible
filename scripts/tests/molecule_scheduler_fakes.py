"""Deterministic fake adapters for the bounded Molecule scenario scheduler.

Every infrastructure effect reaches the scheduler through an injected adapter,
and the fakes here stand in for all of them: the clock, the retained logs, the
child environment, interrupt registration, operator reporting, and telemetry.
Nothing touches the filesystem, the process table, or the real clock, so a run
is fast, repeatable, and entirely determined by its script.

Each adapter records what the scheduler asked of it, so tests can assert the
scheduler's contracts rather than its implementation. Durations are measured in
ticks rather than seconds, so a run is independent of the scheduler's poll
interval.

Scripted process behaviour lives in :mod:`molecule_scheduler_child`, the
in-memory retained logs in :mod:`molecule_scheduler_fake_logs`, and the
recording that drives a whole run lives in
:mod:`molecule_scheduler_simulation`.
"""

import collections.abc as cabc
import dataclasses
import typing as typ

from molecule_scenario_policy import ScenarioCommand
from molecule_scenario_telemetry import Operation, TelemetryEvent

if typ.TYPE_CHECKING:
    from molecule_scenario_protocols import SignalHandler
    from molecule_scheduler_simulation import Simulation

# Length of one scheduler tick in fake seconds. Only the ratio between this and
# the scheduler's poll interval matters; matching it keeps reported durations
# and elapsed milliseconds realistic.
TICK_SECONDS = 0.05

# Signals delivered by successive scripted interrupts. The first interrupt is a
# SIGTERM and the second escalates to SIGINT, mirroring an operator who insists
# after the scheduler has already begun shutting down.
INTERRUPT_SIGNALS = (15, 2)

# The signal a simulated escalation uses, named by its number for the same
# reason as the pair above: the scheduler only ever passes a number through, and
# SIGKILL's number is what makes a scripted child stop ignoring signals.
FORCED_SIGNAL = 9


@dataclasses.dataclass(frozen=True, slots=True)
class ScenarioSpec:
    """Script one scenario process.

    Parameters
    ----------
    duration:
        Scheduler ticks the child runs before it exits on its own.
    exit_code:
        Status the child reports when it exits.
    output_lines:
        Number of evidence lines the child writes to its retained log.
    log_lines:
        Additional lines the child writes before its generic evidence. Tests use
        these to model tool output without teaching the fake a tool-specific
        log format.
    survives_signal:
        When true, the child ignores a forwarded termination signal, so only an
        escalated ``SIGKILL`` stops it.
    """

    duration: int = 1
    exit_code: int = 0
    output_lines: int = 3
    log_lines: tuple[str, ...] = ()
    survives_signal: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class CleanupSpec:
    """Script one cleanup process.

    Parameters
    ----------
    ticks:
        Scheduler ticks the destroy target runs before it is reaped.
    exit_code:
        Status the destroy target reports when it exits.
    timeouts:
        When true, the destroy target outlives its budget and is killed, which
        makes the scheduler report a cleanup failure.
    """

    ticks: int = 1
    exit_code: int = 0
    timeouts: bool = False


class FakeClock:
    """Advance simulated time and deliver due interrupts.

    The scheduler only ever reads the clock and sleeps, so this adapter binds
    those two operations to the simulation's own time base instead of
    reimplementing them.

    Parameters
    ----------
    simulation:
        Simulation that owns the simulated clock reading and advances it.
    """

    # Declared on the class rather than bound in ``__init__``: a checker sees an
    # annotated attribute, but not an annotation attached to an assignment
    # inside a constructor, and an unseen member fails the protocol. The seam's
    # signature is keyword-capable, which ``Callable[[float], None]`` cannot
    # express, so the variadic form is the one that conforms.
    monotonic: cabc.Callable[[], float]
    sleep: cabc.Callable[..., None]

    def __init__(self, simulation: "Simulation") -> None:
        """Bind the clock to its simulation.

        Parameters
        ----------
        simulation:
            Simulation that owns the simulated clock reading and advances it.
        """
        self.monotonic = lambda: simulation.now
        self.sleep = simulation.advance


@dataclasses.dataclass(slots=True)
class FakeEnvironment:
    """Supply a fixed environment for the simulated child processes.

    The simulation reads the identity it needs from the command itself, so this
    fake ignores the command it is handed; only the production adapter has to
    spell it into variable names the Makefile reads.
    """

    @staticmethod
    def scenario_environment(command: ScenarioCommand) -> dict[str, str]:
        """Return a fresh copy of the simulated process environment.

        Parameters
        ----------
        command:
            Command the environment is built for. Unused: the simulation takes
            a child's target and identity from the command it was started with.

        Returns
        -------
        dict[str, str]
            Environment for a child process.
        """
        del command
        return {"FAKE_BASE": "1"}


@dataclasses.dataclass(slots=True)
class FakeSignalRegistrar:
    """Record installed interrupt handlers."""

    handlers: dict[int, cabc.Callable[[int], None]] = dataclasses.field(
        default_factory=dict
    )
    installs: int = 0
    restores: int = 0

    def install(
        self,
        handler: cabc.Callable[[int], None],
    ) -> dict[int, "SignalHandler"]:
        """Install *handler* for every scripted interrupt signal.

        Returns
        -------
        dict[int, SignalHandler]
            Placeholder previous handlers for the installed signals.
        """
        self.installs += 1
        for signum in INTERRUPT_SIGNALS:
            self.handlers[signum] = handler
        return dict.fromkeys(INTERRUPT_SIGNALS, None)

    def restore(self, previous: cabc.Mapping[int, "SignalHandler"]) -> None:
        """Forget the handlers installed for *previous*."""
        self.restores += 1
        for signum in previous:
            self.handlers.pop(signum, None)

    @staticmethod
    def forced_signal() -> int:
        """Return the signal a simulated escalation stops a child with.

        Returns
        -------
        int
            Scripted escalation signal, which the scripted children honour
            even when they ignore every other signal.
        """
        return FORCED_SIGNAL

    def deliver(self, signum: int) -> None:
        """Deliver *signum* to the installed handler.

        Raises
        ------
        RuntimeError
            If no handler is installed, which would mean a signal arrived
            while the scheduler was not watching for one.
        """
        handler = self.handlers.get(signum)
        if handler is None:
            message = f"no handler installed for signal {signum}"
            raise RuntimeError(message)
        handler(signum)


class FakeReporter:
    """Capture operator-facing and diagnostic output.

    Reporting is two list appends, so the recorder binds those appends rather
    than wrapping them.

    Notes
    -----
    The two members are declared on the class because an unseen member fails the
    reporting protocol, and typed variadically because :meth:`list.append` takes
    its argument positionally while the protocol's parameter is keyword-capable.
    """

    line: cabc.Callable[..., None]
    diagnostic: cabc.Callable[..., None]

    def __init__(self) -> None:
        """Start an empty recording."""
        self.lines: list[str] = []
        self.diagnostics: list[str] = []
        self.line = self.lines.append
        self.diagnostic = self.diagnostics.append


class RecordingTelemetry:
    """Capture emitted telemetry events in order.

    Emission is a single append, so the recorder binds that append rather than
    wrapping it.

    Notes
    -----
    As in :class:`FakeReporter`, the member is declared on the class because an
    unseen member fails the telemetry protocol, and typed variadically because
    :meth:`list.append` takes its argument positionally while the protocol's
    parameter is keyword-capable.
    """

    emit: cabc.Callable[..., None]

    def __init__(self) -> None:
        """Start an empty recording."""
        self.events: list[TelemetryEvent] = []
        self.emit = self.events.append

    def select(self, *, operation: Operation | None = None) -> list[TelemetryEvent]:
        """Return captured events, optionally restricted to *operation*.

        Returns
        -------
        list[TelemetryEvent]
            Captured events in emission order.
        """
        if operation is None:
            return list(self.events)
        return [event for event in self.events if event.operation == operation]

    def by_identity(self, operation: Operation) -> dict[str, list[TelemetryEvent]]:
        """Return captured events grouped by scenario identity.

        Parameters
        ----------
        operation:
            Operation whose events are grouped.

        Returns
        -------
        dict[str, list[TelemetryEvent]]
            Events for *operation*, keyed by the bounded scenario identity.
        """
        grouped: dict[str, list[TelemetryEvent]] = {}
        for event in self.select(operation=operation):
            grouped.setdefault(event.scenario or "", []).append(event)
        return grouped
