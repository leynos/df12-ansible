"""Track interrupts and forward them to every active scenario process group.

An interrupt must stop admission immediately, reach the scenario that is
running right now, and reach any scenario admitted while the handler is still
running. The state here records the first signal, escalates a second one, and
keeps its own view of the active children, so the scheduler only has to call
:meth:`~molecule_scenario_signals._SignalState.handle` and then ask which
children have terminated.

Which signal an operator interrupts with, and which one an escalation uses, both
belong to the injected signal adapter, so no signal constant is named here.
"""

from molecule_scenario_events import _interrupt_event
from molecule_scenario_processes import _ActiveScenario
from molecule_scenario_protocols import SchedulerRuntime
from molecule_scenario_telemetry import (
    Event,
    Outcome,
)


class _SignalState:
    """Forward interrupts to every active scenario process group."""

    def __init__(self, runtime: SchedulerRuntime, worker_limit: int) -> None:
        """Initialize an uninterrupted scheduler with no active children.

        Parameters
        ----------
        runtime:
            Injected infrastructure adapters.
        worker_limit:
            Configured maximum number of concurrent scenario processes.
        """
        self.signum: int | None = None
        self.forward_signal: int | None = None
        self.active: dict[int, _ActiveScenario] = {}
        self._runtime = runtime
        self._worker_limit = worker_limit
        # A handler runs in whatever frame the signal interrupted, so it must
        # not write: a diagnostic emitted from here can re-enter the buffered
        # stream that interrupted frame still holds and raise instead of
        # forwarding the signal. The handler records the events it owes, and
        # the supervision loop emits them.
        self._pending_events: list[tuple[Event, Outcome, int]] = []

    def handle(self, signum: int) -> None:
        """Stop admission, forward the signal, and record the events owed.

        Notes
        -----
        Forwarding happens here because the process groups must be told now;
        the two telemetry events are queued for :meth:`drain_pending`.
        """
        should_escalate = self.signum is not None
        self.signum = signum
        forwarded_signal = (
            self._runtime.signals.forced_signal() if should_escalate else signum
        )
        self.forward_signal = forwarded_signal
        self._pending_events.append((Event.START, Outcome.RECEIVED, signum))
        self._forward_to_active(forwarded_signal)
        escalation = Outcome.ESCALATED if should_escalate else Outcome.FORWARDED
        self._pending_events.append((Event.FINISH, escalation, forwarded_signal))

    def drain_pending(self) -> None:
        """Emit every interruption event recorded since the last drain.

        Notes
        -----
        Callers drain from the main loop, where writing to the telemetry sink
        and the diagnostic stream is safe.
        """
        pending, self._pending_events = self._pending_events, []
        for event, outcome, signum in pending:
            self._runtime.telemetry.emit(
                _interrupt_event(event, outcome, signum, self._worker_limit)
            )

    def forward_pending(self, scenario: _ActiveScenario) -> None:
        """Forward an already-received interrupt to a late-registered child.

        Admission can start a scenario while a signal is being handled, so a
        process group registered after that signal must still be told about it;
        otherwise it runs to completion while the scheduler cancels the rest.
        """
        if self.forward_signal is not None:
            self._forward(scenario, self.forward_signal)

    def completed_process_ids(self) -> list[int]:
        """Return the process ids of children that have already terminated.

        Returns
        -------
        list[int]
            Process ids ready to be finished.
        """
        return [
            process_id
            for process_id, scenario in self.active.items()
            if scenario.process.poll() is not None
        ]

    def _forward_to_active(self, forwarded_signal: int) -> None:
        """Send *forwarded_signal* to every registered scenario group."""
        for scenario in tuple(self.active.values()):
            self._forward(scenario, forwarded_signal)

    @staticmethod
    def _forward(scenario: _ActiveScenario, forwarded_signal: int) -> None:
        """Send *forwarded_signal* to one scenario process group."""
        scenario.process.signal_group(forwarded_signal)
