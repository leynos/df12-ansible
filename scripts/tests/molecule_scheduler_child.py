"""Simulate one scripted child process and record what it did.

A :class:`FakeChild` stands in for a scenario or a destroy target: it exits on
its own once its scripted duration elapses, ignores a forwarded termination
signal when its script says so, and writes its evidence to an in-memory log.
:class:`FakeProcessPlatform` hands those children to the scheduler through the
same interface the production adapter implements.

The records the scheduler's decisions produce — the admissions it made and the
cleanups it ran — are defined here too, so the simulation in
:mod:`molecule_scheduler_simulation` needs only to collect them.

This module imports only :mod:`molecule_scheduler_fakes`; the reference back to
the simulation is an annotation, resolved by the type checker alone.
"""

import collections.abc as cabc
import dataclasses
import typing as typ

from molecule_scenario_policy import ScenarioCommand
from molecule_scenario_telemetry import Outcome
from molecule_scheduler_fakes import (
    FORCED_SIGNAL,
    TICK_SECONDS,
    CleanupSpec,
    ScenarioSpec,
)

if typ.TYPE_CHECKING:
    from molecule_scheduler_simulation import Simulation


@dataclasses.dataclass(frozen=True, slots=True)
class Admission:
    """Record one admitted scenario.

    Parameters
    ----------
    target:
        Scenario target that was started.
    ordinal:
        Zero-based position of the target in the run.
    suffix:
        Instance suffix the scheduler named the child with.
    tick:
        Scheduler tick at which the child was admitted.
    """

    target: str
    ordinal: int
    suffix: str
    tick: int


@dataclasses.dataclass(frozen=True, slots=True)
class Cleanup:
    """Record one cleanup process.

    Parameters
    ----------
    target:
        Cleanup target that was started.
    suffix:
        Instance suffix exported to the cleanup child.
    ordinal:
        Zero-based position of the scenario it cleans up after.
    tick:
        Scheduler tick at which the cleanup child was admitted.
    outcome:
        ``success``, ``failure``, or ``timeout``.
    """

    target: str
    suffix: str
    ordinal: int
    tick: int
    outcome: Outcome


@dataclasses.dataclass(slots=True, eq=False)
class FakeChild:
    """One simulated child process and its process group.

    Identity, not field equality, distinguishes children, so the simulation can
    track the live ones in a set while their exit status changes.

    Parameters
    ----------
    simulation:
        Simulation that records this child's progress.
    pid:
        Simulated process id, which also names the child's process group.
    target:
        Scenario or cleanup target the child runs.
    suffix:
        Instance suffix the scheduler named the child with.
    started_tick:
        Scheduler tick at which the child was admitted.
    spec:
        Scripted duration and exit code for a scenario child.
    cleanup:
        Scripted behaviour for a cleanup child, ``None`` for a scenario.
    stream:
        Binary stream the child writes its retained log through.
    """

    simulation: "Simulation"
    pid: int
    target: str
    suffix: str
    started_tick: int
    spec: ScenarioSpec
    cleanup: CleanupSpec | None
    stream: typ.IO[bytes]
    returncode: int | None = None
    _finished: bool = False

    def poll(self) -> int | None:
        """Return the exit status, or ``None`` while the child still runs.

        Returns
        -------
        int | None
            Exit status once the child has terminated, otherwise ``None``.
        """
        self._finish_if_due()
        return self.returncode

    def wait(self) -> int:
        """Return the child's exit status.

        Returns
        -------
        int
            Exit status, negative when the child was killed by a signal.

        Raises
        ------
        RuntimeError
            If the child has not terminated, which would mean the scheduler
            blocked on a live child instead of polling it.
        """
        self._finish_if_due()
        if self.returncode is None:
            message = f"the scheduler waited on a running child: {self.target}"
            raise RuntimeError(message)
        return self.returncode

    def wait_or_kill(self, timeout: float) -> int | None:
        """Advance the cleanup child and report its bounded outcome.

        Returns
        -------
        int | None
            Exit status, or ``None`` when the child was killed for exceeding
            *timeout*.
        """
        cleanup = self.cleanup or CleanupSpec()
        self.simulation.advance(cleanup.ticks * TICK_SECONDS)
        if cleanup.timeouts:
            self.simulation.record_cleanup(self, Outcome.TIMEOUT)
            return None
        self.returncode = cleanup.exit_code
        outcome = Outcome.SUCCESS if cleanup.exit_code == 0 else Outcome.FAILURE
        self.simulation.record_cleanup(self, outcome)
        return cleanup.exit_code

    def signal_group(self, signum: int) -> None:
        """Record the forwarding and terminate the child if it still runs."""
        self.simulation.forwards.append((self.pid, signum))
        if self.returncode is None and not self._ignores(signum):
            self.write(f"killed by signal {signum}\n")
            self.returncode = -signum
            self.simulation.register_stop(self)

    def _ignores(self, signum: int) -> bool:
        """Return whether the scripted child survives *signum*.

        Returns
        -------
        bool
            ``True`` when the script says the child ignores this signal.
        """
        return self.spec.survives_signal and signum != FORCED_SIGNAL

    def write(self, text: str) -> None:
        """Write *text* to the child's retained log."""
        self.stream.write(text.encode())

    def _finish_if_due(self) -> None:
        """Mark the child finished once its simulated duration has elapsed."""
        if self._finished or self.returncode is not None:
            return
        if self.simulation.tick < self.started_tick + self.spec.duration:
            return
        self._finished = True
        self.returncode = self.spec.exit_code
        self.simulation.register_stop(self)
        for line in self.spec.log_lines:
            self.write(f"{line}\n")
        for index in range(self.spec.output_lines):
            self.write(f"evidence for {self.target} line {index + 1}\n")
        self.simulation.finished.append(self.target)
        self.simulation.completions.append((self.target, self.simulation.tick))


class FakeProcessPlatform:
    """Start simulated child processes.

    Parameters
    ----------
    simulation:
        Simulation that records the started children.
    """

    def __init__(self, simulation: "Simulation") -> None:
        """Bind the platform to its simulation.

        Parameters
        ----------
        simulation:
            Simulation that records the started children.
        """
        self._simulation = simulation

    def start(
        self,
        command: ScenarioCommand,
        environment: cabc.Mapping[str, str],
        output: typ.IO[bytes],
    ) -> FakeChild:
        """Start a simulated child for *command*.

        Parameters
        ----------
        command:
            Command identifying the target the child runs and the instance
            identity it carries. The adapter that would spell it for a real
            process API is the one under test elsewhere; a simulated run reads
            the domain value directly.
        environment:
            Environment the child inherits. Unused, for the same reason.
        output:
            Stream the child writes its retained log through.

        Returns
        -------
        FakeChild
            Handle for the started child.
        """
        del environment
        return self._simulation.start_child(command, output)
