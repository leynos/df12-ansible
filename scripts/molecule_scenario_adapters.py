"""Perform the infrastructure effects the scenario scheduler depends on.

The scheduler and the scenario lifecycle decide *what* to do; the small
adapters in this module perform the side effects those decisions require. Every
direct call to ``os.environ``, ``os.killpg``, ``subprocess.Popen``,
``time.monotonic``, ``time.sleep``, ``signal.signal``, ``os.cpu_count``, and
``print`` lives here behind a protocol from :mod:`molecule_scenario_protocols`,
and :mod:`molecule_scenario_logs` holds the file-backed log seam. Orchestration
therefore stays deterministic and every transition can be driven by a fake
adapter.

The host-specific spellings live here too. A scenario command arrives as a
domain value from :mod:`molecule_scenario_policy`, and this module decides which
argument vector runs it, which environment variables name it, and which signals
an interrupt uses.
"""

import collections.abc as cabc
import contextlib
import os
import re
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - supervises child Make processes.
import sys
import time
import types
import typing as typ
from pathlib import Path

from molecule_scenario_logs import PathLogStore
from molecule_scenario_policy import ScenarioCommand
from molecule_scenario_protocols import (
    ChildProcess,
    SchedulerRuntime,
    SignalHandler,
)
from molecule_scenario_telemetry_retention import retaining_telemetry

# Make's flag for a nested invocation. The scheduler prints one progress line
# per scenario itself, so the Make it starts must not reprint its directory
# banner into the retained log.
MAKE_NO_PRINT_DIRECTORY = "--no-print-directory"

# Variable names the private scenario targets read: a scenario's containers are
# named after the instance suffix, and the scheduler marks the run as the owner
# of that scenario's cleanup so the private targets do not tear down twice.
SCENARIO_SUFFIX_VARIABLE = "MOLECULE_INSTANCE_SUFFIX"
SCENARIO_STATE_VARIABLE = "MOLECULE_EPHEMERAL_DIRECTORY"
SCHEDULER_OWNS_CLEANUP_VARIABLE = "MOLECULE_SCHEDULER_OWNS_CLEANUP"

# A suffix becomes a Make assignment and a container name, so it must survive
# both without quoting. The policy already sanitises generated values; this
# check refuses a hand-built command that bypassed it.
SAFE_SUFFIX_PATTERN = re.compile(r"[A-Za-z0-9_.-]+")
# The suffix also names a directory beneath the log root, so a bare relative
# component would leave it even though every character is permitted. The
# Makefile refuses the same two values when it parses a run identity.
RESERVED_SUFFIXES = frozenset({".", ".."})
UNSAFE_SUFFIX_ERROR = (
    "refusing to run {target}: MOLECULE_INSTANCE_SUFFIX={suffix!r} contains "
    "characters outside [A-Za-z0-9_.-]"
)
RESERVED_SUFFIX_ERROR = (
    "refusing to run {target}: MOLECULE_INSTANCE_SUFFIX={suffix!r} must name a "
    "single path component, so '.' and '..' are not allowed"
)

# Signals an operator uses to stop a run: an interactive interrupt, and the
# termination request a supervisor or a continuous-integration runner sends.
INTERRUPT_SIGNALS = (signal.SIGINT, signal.SIGTERM)


def host_processor_count() -> int:
    """Return the number of processors this host makes available.

    Returns
    -------
    int
        Processor count reported by the operating system, or ``1`` when the
        platform refuses to report one. The composition root reads the host
        here so the worker-count policy stays a pure function of a passed-in
        fact.
    """
    return os.cpu_count() or 1


class SystemClock:
    """Measure wall-clock time with :func:`time.monotonic`."""

    @staticmethod
    def monotonic() -> float:
        """Return seconds from an arbitrary monotonic origin.

        Returns
        -------
        float
            Current reading of the monotonic clock.
        """
        return time.monotonic()

    @staticmethod
    def sleep(seconds: float) -> None:
        """Yield the CPU for *seconds*."""
        time.sleep(seconds)


class SubprocessChild(subprocess.Popen[bytes]):
    """Child process that leads its own process group.

    :class:`subprocess.Popen` already supplies the process id, the
    non-blocking status check, and the blocking wait the scheduler needs, so
    this adapter extends it with the two process-group operations a bare
    ``Popen`` cannot express rather than re-exposing what it already has.

    Parameters
    ----------
    argv:
        Command and arguments to run.
    environment:
        Environment the child inherits.
    output:
        Handle that receives the child's standard output and error.
    """

    def __init__(
        self,
        argv: cabc.Sequence[str],
        environment: cabc.Mapping[str, str],
        output: typ.IO[bytes],
    ) -> None:
        """Start *argv* in a new session with *output* as its stdout.

        Notes
        -----
        A failure to start propagates the :class:`OSError` raised by
        :class:`subprocess.Popen`.
        """
        # The child leads its own process group so an interrupt reaches the
        # whole scenario rather than just the Make process.
        super().__init__(
            list(argv),
            env=dict(environment),
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    def wait_or_kill(self, timeout: float) -> int | None:
        """Wait up to *timeout* seconds, killing the group on expiry.

        Returns
        -------
        int | None
            The child's exit status, or ``None`` when the child was killed for
            exceeding *timeout*. Reaping after the kill keeps the run free of
            zombie processes.
        """
        try:
            return self.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.signal_group(signal.SIGKILL)
            self.wait()
            return None

    def signal_group(self, signum: int) -> None:
        """Send *signum* to the child's process group, ignoring a dead group."""
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.pid, signum)


def scenario_argv(command: ScenarioCommand) -> tuple[str, ...]:
    """Return the argument vector that runs *command*.

    The suffix and cleanup-ownership marker are child Make assignments rather
    than inherited environment alone. A command-line value on an outer
    invocation travels through ``MAKEFLAGS`` and outranks the environment, so
    only an assignment on the child's own command line keeps each worker's
    derived identity.

    Returns
    -------
    tuple[str, ...]
        Make invocation carrying the private target, with Make's directory
        banner suppressed so the retained log holds scenario output alone.

    Raises
    ------
    ValueError
        If the command's suffix is not safe to pass as a Make assignment, or
        names the relative path components ``.`` or ``..``.
    """
    if SAFE_SUFFIX_PATTERN.fullmatch(command.suffix) is None:
        message = UNSAFE_SUFFIX_ERROR.format(
            target=command.target, suffix=command.suffix
        )
        raise ValueError(message)
    if command.suffix in RESERVED_SUFFIXES:
        message = RESERVED_SUFFIX_ERROR.format(
            target=command.target, suffix=command.suffix
        )
        raise ValueError(message)
    return (
        command.program,
        MAKE_NO_PRINT_DIRECTORY,
        f"{SCENARIO_SUFFIX_VARIABLE}={command.suffix}",
        f"{SCHEDULER_OWNS_CLEANUP_VARIABLE}=1",
        command.target,
    )


class SubprocessPlatform:
    """Start child processes with :class:`subprocess.Popen`."""

    @staticmethod
    def start(
        command: ScenarioCommand,
        environment: cabc.Mapping[str, str],
        output: typ.IO[bytes],
    ) -> ChildProcess:
        """Start *command* in a new session with *output* as its stdout.

        Returns
        -------
        ChildProcess
            Handle for the started child.

        Notes
        -----
        A failure to start propagates the :class:`OSError` raised by
        :class:`subprocess.Popen`.
        """
        return SubprocessChild(scenario_argv(command), environment, output)


class OsEnvironment:
    """Inherit the process environment and export the scenario's identity."""

    @staticmethod
    def scenario_environment(command: ScenarioCommand) -> dict[str, str]:
        """Return a fresh, mutable environment for *command*.

        Returns
        -------
        dict[str, str]
            Environment inherited by a child process, carrying the scenario's
            instance suffix, private Molecule state directory, and the marker
            that the scheduler owns that scenario's cleanup. Matching test and
            cleanup commands reuse the same state, while separate runs cannot
            share generated inventories.
        """
        environment = os.environ.copy()
        environment[SCENARIO_SUFFIX_VARIABLE] = command.suffix
        # Molecule's default directory depends on the role basename, which is
        # shared by linked worktrees. Inventory must follow our instance identity.
        environment[SCENARIO_STATE_VARIABLE] = str(
            Path.home()
            / ".ansible"
            / "tmp"
            / "dev-env-rocky-molecule-state"
            / command.suffix
        )
        environment[SCHEDULER_OWNS_CLEANUP_VARIABLE] = "1"
        return environment


class SystemSignalRegistrar:
    """Install interrupt handlers with :func:`signal.signal`."""

    @staticmethod
    def install(
        handler: cabc.Callable[[int], None],
    ) -> dict[int, SignalHandler]:
        """Install *handler* for every signal an operator interrupts with.

        Returns
        -------
        dict[int, SignalHandler]
            Previously installed handler for each watched signal, keyed by
            signal.
        """

        def handle(signum: int, _frame: types.FrameType | None) -> None:
            """Adapt a real signal handler's signature to the injected seam."""
            handler(signum)

        return {signum: signal.signal(signum, handle) for signum in INTERRUPT_SIGNALS}

    @staticmethod
    def restore(previous: cabc.Mapping[int, SignalHandler]) -> None:
        """Restore the handlers reported by :meth:`install`."""
        for signum, previous_handler in previous.items():
            signal.signal(signum, previous_handler)

    @staticmethod
    def forced_signal() -> int:
        """Return the signal that cannot be caught or ignored.

        Returns
        -------
        int
            ``SIGKILL``, which the scheduler escalates to when an operator
            insists on a shutdown the first signal did not complete.
        """
        return signal.SIGKILL


class StreamReporter:
    """Report progress on ``stdout`` and diagnostics on ``stderr``."""

    @staticmethod
    def line(text: str) -> None:
        """Write one operator-facing progress line."""
        print(text, file=sys.stdout, flush=True)

    @staticmethod
    def diagnostic(text: str) -> None:
        """Write one machine-readable diagnostic line."""
        print(text, file=sys.stderr, flush=True)


@contextlib.contextmanager
def production_runtime(log_directory: str) -> cabc.Iterator[SchedulerRuntime]:
    """Yield the runtime that talks to the real operating system.

    The runtime is scoped to the block because its retained telemetry holds an
    open file, which is closed when the run ends.

    Parameters
    ----------
    log_directory:
        Host directory the run's retained scenario logs are written into. The
        run's bounded telemetry is retained there too, beside the logs whose
        durations it records.

    Yields
    ------
    SchedulerRuntime
        Adapters backed by the process environment, the filesystem, real child
        processes, real signals, and the standard streams.
    """
    reporter = StreamReporter()
    with retaining_telemetry(log_directory, reporter.diagnostic) as telemetry:
        yield SchedulerRuntime(
            clock=SystemClock(),
            processes=SubprocessPlatform(),
            logs=PathLogStore(log_directory),
            environment=OsEnvironment(),
            signals=SystemSignalRegistrar(),
            report=reporter,
            telemetry=telemetry,
        )
