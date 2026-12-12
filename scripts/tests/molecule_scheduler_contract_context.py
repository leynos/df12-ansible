"""Bind the facts every scheduler contract check reads from one run.

Every check needs the same three things: the completed simulation, the targets
admission started, and the terminal status each target reported. Passing them
around separately invites a caller to pair one run's statuses with another
run's admissions, so :class:`RunContract` binds them once, in the stable
summary order, and derives the questions more than one check asks: whether a
target was admitted, which destroy targets the run owes, and when admission
could no longer continue.
"""

import collections.abc as cabc
import dataclasses

from molecule_scheduler_contract_scripts import CLEANUP_STATUSES
from molecule_scheduler_output import summary_rows
from molecule_scheduler_simulation import Simulation


@dataclasses.dataclass(frozen=True, slots=True)
class RunContract:
    """Hold one completed run and the facts every check reads from it.

    Parameters
    ----------
    simulation:
        Completed simulation whose recorded behaviour is checked.
    admitted:
        Targets admission started, in scheduled order.
    statuses:
        Terminal status each target reported, in the stable summary order.
    """

    simulation: Simulation
    admitted: tuple[str, ...]
    statuses: cabc.Mapping[str, str]

    def is_admitted_target(self, target: str) -> bool:
        """Return whether admission started *target*.

        Returns
        -------
        bool
            ``True`` when *target* was admitted.
        """
        return target in self.admitted

    def is_interrupted(self) -> bool:
        """Return whether an external signal reached the run.

        Returns
        -------
        bool
            ``True`` when at least one signal was delivered.
        """
        return bool(self.simulation.delivered_signals)

    def expected_cleanup_targets(self) -> set[str]:
        """Return the destroy targets owed for the run's abnormal scenarios.

        Returns
        -------
        set[str]
            Cleanup target of every admitted scenario that ended abnormally.
        """
        return {
            self.simulation.cleanup_target_for(target)
            for target in self.admitted
            if self.statuses[target] in CLEANUP_STATUSES
        }

    def failure_stop_ticks(self) -> list[int]:
        """Return the ticks at which admission could no longer continue.

        Returns
        -------
        list[int]
            Ticks of the first signal and of every collected scenario failure.
        """
        failing = _failing_targets(self.simulation)
        collected = [
            tick for target, tick in self.simulation.completions if target in failing
        ]
        return [*collected, *self.simulation.delivered_ticks]


def _failing_targets(simulation: Simulation) -> set[str]:
    """Return the scheduled targets whose scripted process exits non-zero.

    Returns
    -------
    set[str]
        Targets scripted to fail.
    """
    return {
        target
        for target, spec in zip(simulation.targets, simulation.specs, strict=True)
        if spec.exit_code != 0
    }


def run_contract(simulation: Simulation) -> RunContract:
    """Return the contract context for one completed *simulation*.

    Returns
    -------
    RunContract
        Admissions and statuses read from *simulation*.
    """
    return RunContract(
        simulation,
        tuple(simulation.admitted_targets()),
        summary_rows(simulation),
    )
