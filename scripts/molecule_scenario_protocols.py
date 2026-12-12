"""Define the infrastructure seams the scenario scheduler depends on.

The scheduler and the scenario lifecycle decide *what* to do; everything in
:mod:`molecule_scenario_adapters` performs the side effects those decisions
require. This module holds the narrow protocols between them, so orchestration
depends only on a shape it can be handed a fake for, and never on the operating
system itself.

The protocol set is deliberately small: a clock, a process platform, a log
store, an environment provider, a signal registrar, a reporter, and a telemetry
sink. Each one names a single category of effect, so a fake can replace exactly
one of them without modelling anything it does not need.

Each protocol also owns the host-specific representation of what it is handed:
the caller passes a domain value such as a
:class:`~molecule_scenario_policy.ScenarioCommand`, and the adapter decides
which environment variables that command needs, how it is spelled for the
platform's process API, and which signals an interrupt uses.
"""

import collections.abc as cabc
import dataclasses
import types
import typing as typ

from molecule_scenario_policy import ScenarioCommand
from molecule_scenario_telemetry import Telemetry

# Handler shape accepted and returned by :func:`signal.signal`.
type SignalHandler = cabc.Callable[[int, types.FrameType | None], object] | int | None


class Clock(typ.Protocol):
    """Measure and wait for wall-clock time."""

    def monotonic(self) -> float:
        """Return seconds from an arbitrary monotonic origin."""
        ...

    def sleep(self, seconds: float) -> None:
        """Yield the CPU for *seconds*."""
        ...


class ChildProcess(typ.Protocol):
    """Control one started child process group."""

    @property
    def pid(self) -> int:
        """Process id that identifies the child's process group."""
        ...

    def poll(self) -> int | None:
        """Return the exit status, or ``None`` while the child still runs."""
        ...

    def wait(self) -> int:
        """Block until the child exits and return its status."""
        ...

    def wait_or_kill(self, timeout: float) -> int | None:
        """Wait up to *timeout* seconds for the child.

        Returns
        -------
        int | None
            The child's exit status, or ``None`` when the child outlived its
            budget and its process group had to be killed and reaped.
        """
        ...

    def signal_group(self, signum: int) -> None:
        """Send *signum* to the child's process group, ignoring a dead group."""
        ...


class ProcessPlatform(typ.Protocol):
    """Start child processes in isolated sessions."""

    def start(
        self,
        command: ScenarioCommand,
        environment: cabc.Mapping[str, str],
        output: typ.IO[bytes],
    ) -> ChildProcess:
        """Start *command* in a new session with *output* as its stdout.

        Parameters
        ----------
        command:
            Domain value naming the program, the target, and the scenario's
            instance suffix. The adapter spells it for its own process API.
        environment:
            Environment the child inherits.
        output:
            Handle that receives the child's standard output and error.

        Returns
        -------
        ChildProcess
            Handle for the started child.

        Raises
        ------
        OSError
            If the child process cannot be started.
        """
        ...


class LogSink(typ.Protocol):
    """Append-only scenario log retained on disk."""

    @property
    def path(self) -> str:
        """Operator-facing location of the retained log."""
        ...

    @property
    def stream(self) -> typ.IO[bytes]:
        """Binary stream handed to a child's stdout."""
        ...

    def write_text(self, text: str) -> None:
        """Append *text* to the retained log."""
        ...

    def close(self) -> None:
        """Release the log handle."""
        ...


class LogStore(typ.Protocol):
    """Create and read the retained per-scenario logs.

    The store is bound to the run's log directory when it is built, so a caller
    asks for a log by name and never handles a filesystem path. That keeps the
    directory a host concern the composition root supplies, and leaves the
    scheduler naming logs rather than locating them.
    """

    def create_directory(self) -> None:
        """Create the run's log directory and its parents when absent."""
        ...

    def open_log(self, name: str) -> LogSink:
        """Open the log called *name*, truncating any earlier contents.

        Returns
        -------
        LogSink
            Sink that owns the opened log handle.
        """
        ...

    def read_log(self, path: str) -> str:
        """Return the retained contents of *path*.

        Parameters
        ----------
        path:
            Location a sink reported through :attr:`LogSink.path`. Reading is
            keyed by location rather than by name so a caller holding a result
            can still read it after the run has moved on.

        Returns
        -------
        str
            Log contents, with undecodable bytes replaced.

        Raises
        ------
        OSError
            If *path* cannot be read, for example because it does not exist or
            the process lacks permission to open it. Callers that only decorate
            a report must handle this rather than let it mask the result they
            already hold.
        """
        ...


class EnvironmentProvider(typ.Protocol):
    """Supply the environment a scenario command inherits."""

    def scenario_environment(self, command: ScenarioCommand) -> dict[str, str]:
        """Return a fresh, mutable environment for *command*.

        The adapter owns the variable names its platform's targets read: it
        exports the command's suffix as the scenario's instance identity and
        marks the run as owning that scenario's cleanup.

        Returns
        -------
        dict[str, str]
            Environment inherited by a child process.
        """
        ...


class SignalRegistrar(typ.Protocol):
    """Install and restore interrupt handlers."""

    def install(
        self,
        handler: cabc.Callable[[int], None],
    ) -> dict[int, SignalHandler]:
        """Install *handler* for every signal this platform watches.

        The watched set is the adapter's decision rather than the scheduler's:
        an operator interrupts a run with the signals their platform delivers,
        and the scheduler only says what to do once one arrives.

        Returns
        -------
        dict[int, SignalHandler]
            Previously installed handler for each watched signal, keyed by
            signal.
        """
        ...

    def restore(self, previous: cabc.Mapping[int, SignalHandler]) -> None:
        """Restore the handlers reported by :meth:`install`."""
        ...

    def forced_signal(self) -> int:
        """Return the signal that cannot be caught or ignored.

        The scheduler escalates to it when an operator insists on a shutdown
        the first signal did not complete, so which signal ends an unresponsive
        child is the platform's decision.
        """
        ...


class Reporter(typ.Protocol):
    """Report progress to the operator-facing streams."""

    def line(self, text: str) -> None:
        """Write one operator-facing progress line."""
        ...

    def diagnostic(self, text: str) -> None:
        """Write one machine-readable diagnostic line."""
        ...


@dataclasses.dataclass(frozen=True, slots=True)
class SchedulerRuntime:
    """Bundle the infrastructure adapters a scheduler run depends on.

    Parameters
    ----------
    clock:
        Monotonic time and sleeping.
    processes:
        Child process launch and process-group signalling.
    logs:
        Retained per-scenario log creation and reading.
    environment:
        Base environment for child processes.
    signals:
        Interrupt handler installation and restoration.
    report:
        Operator-facing progress output.
    telemetry:
        Bounded structured event collection.
    """

    clock: Clock
    processes: ProcessPlatform
    logs: LogStore
    environment: EnvironmentProvider
    signals: SignalRegistrar
    report: Reporter
    telemetry: Telemetry
