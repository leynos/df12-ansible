"""Script the external signals an operator sends during one scheduler run.

A signal reaches a running scheduler at an arbitrary bytecode boundary, so a
simulated run needs two delivery points rather than one: a tick boundary, which
a scheduler only sees between scheduling iterations, and the inside of one
admission's start call, which is where a handler can still run in the middle of
a burst. :class:`SignalScript` owns both, together with the record of what was
delivered, so the simulation module stays about the run it drives.
"""

import collections.abc as cabc
import dataclasses

from molecule_scheduler_fakes import INTERRUPT_SIGNALS


@dataclasses.dataclass
class SignalScript:
    """Deliver scripted signals and record every delivery.

    Parameters
    ----------
    deliver:
        Callback that hands a signal to the scheduler's installed handlers.
    interrupt_ticks:
        Scheduler ticks at which an external signal arrives. The first
        interrupt is a SIGTERM and a second escalates to SIGINT.
    admission_signals:
        Signals that arrive while the child for the named admission ordinal is
        being started, mapped from that ordinal to a signal number.

    Attributes
    ----------
    delivered_signals:
        Signal numbers delivered so far, in delivery order.
    delivered_ticks:
        Tick each delivered signal arrived at, in the same order.
    """

    deliver: cabc.Callable[[int], None]
    interrupt_ticks: cabc.Sequence[int] = ()
    admission_signals: cabc.MutableMapping[int, int] = dataclasses.field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        """Normalise the scripted inputs and start the delivery record."""
        self.interrupt_ticks = tuple(sorted(self.interrupt_ticks))
        self.admission_signals = dict(self.admission_signals)
        self.delivered_signals: list[int] = []
        self.delivered_ticks: list[int] = []
        self._pending = list(self.interrupt_ticks)

    def advance_to(self, tick: int) -> None:
        """Deliver every interrupt scripted for *tick* or an earlier tick.

        Parameters
        ----------
        tick:
            Tick the simulated run has just reached.
        """
        while self._pending and self._pending[0] <= tick:
            index = len(self.delivered_signals) % len(INTERRUPT_SIGNALS)
            signum = INTERRUPT_SIGNALS[index]
            self._pending.pop(0)
            self._record(signum, tick)

    def record_admission(self, ordinal: int, tick: int) -> None:
        """Deliver the signal scripted for the admission at *ordinal*.

        The signal is delivered while the child that ordinal just started is
        still unregistered: the scheduler records it only once the start call
        returns, so this reproduces the one interleaving a tick-driven
        interrupt cannot reach, namely a handler running inside a burst of
        admissions.

        Parameters
        ----------
        ordinal:
            Scheduled position of the scenario whose child is being started.
        tick:
            Tick the admission is starting at.
        """
        signum = self.admission_signals.pop(ordinal, None)
        if signum is not None:
            self._record(signum, tick)

    def _record(self, signum: int, tick: int) -> None:
        """Record one delivery and hand the signal to the scheduler."""
        self.delivered_signals.append(signum)
        self.delivered_ticks.append(tick)
        self.deliver(signum)
