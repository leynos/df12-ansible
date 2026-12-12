"""Drive one whole scheduler run against deterministic fake infrastructure.

A :class:`Simulation` scripts a run: each scenario target gets a duration in
scheduler ticks, an exit code, and a log body, external signals arrive at fixed
ticks or while a named admission is starting its child, and cleanup targets
complete on demand. Running it exercises the real
scheduling policy through the injected adapters in
:mod:`molecule_scheduler_fakes` and the scripted children in
:mod:`molecule_scheduler_child`.

The simulation records everything the scheduler did — admission order,
concurrency high-water mark, instance suffixes, cleanup targets, forwarded
signals, and printed output — so tests assert the scheduler's contracts rather
than its implementation.
"""

import collections.abc as cabc
import dataclasses
import typing as typ
from pathlib import Path

from molecule_scenario_policy import (
    CLEANUP_TARGET_PREFIX,
    RunnerConfig,
    ScenarioCommand,
    bounded_identifier,
    scenario_cleanup_target,
)
from molecule_scenario_protocols import SchedulerRuntime
from molecule_scenario_scheduler import run_scenarios
from molecule_scenario_telemetry import Outcome
from molecule_scheduler_child import (
    Admission,
    Cleanup,
    FakeChild,
    FakeProcessPlatform,
)
from molecule_scheduler_fake_logs import FakeLogStore
from molecule_scheduler_fakes import (
    TICK_SECONDS,
    CleanupSpec,
    FakeClock,
    FakeEnvironment,
    FakeReporter,
    FakeSignalRegistrar,
    RecordingTelemetry,
    ScenarioSpec,
)
from molecule_scheduler_signal_script import SignalScript

# Fixed log directory for every simulated run, so snapshots of scheduler output
# never embed a host path.
LOG_DIRECTORY = Path("/fake/logs")


@dataclasses.dataclass
class Simulation:
    """Deterministic fake infrastructure for one scheduler run.

    The scripted inputs are dataclass fields, so a caller configures a run with
    exactly the keywords it cares about; every recording and derived field is
    built by :meth:`__post_init__`.

    Parameters
    ----------
    targets:
        Scenario targets in scheduled order.
    specs:
        One scripted process per target, in the same order.
    interrupts:
        Scheduler ticks at which an external signal arrives. The first
        interrupt is a SIGTERM and a second escalates to SIGINT.
    admission_signals:
        Signals that arrive while the child for the named admission ordinal is
        being started, mapped from that ordinal to a signal number. The two
        delivery points are the ones :class:`SignalScript` reaches.
    cleanup_specs:
        Scripted behaviour per cleanup target, defaulting to a destroy target
        that exits successfully after one tick.
    start_failures:
        Targets whose process cannot be started at all.
    jobs:
        Configured worker limit recorded in telemetry.
    log_failures:
        Log reads the run must survive, mapped from scenario target to the
        :class:`OSError` the store raises for that scenario's log.
    """

    targets: cabc.Sequence[str]
    specs: cabc.Sequence[ScenarioSpec]
    interrupts: cabc.Sequence[int] = ()
    admission_signals: cabc.MutableMapping[int, int] = dataclasses.field(
        default_factory=dict
    )
    cleanup_specs: cabc.Mapping[str, CleanupSpec] = dataclasses.field(
        default_factory=dict
    )
    start_failures: cabc.Iterable[str] = ()
    jobs: int = 2
    log_failures: cabc.Mapping[str, OSError] = dataclasses.field(default_factory=dict)

    def __post_init__(self) -> None:
        """Build the recording state and the injected runtime."""
        self.targets = tuple(self.targets)
        self.specs = tuple(self.specs)
        self.interrupt_ticks = tuple(sorted(self.interrupts))
        self.admission_signals = dict(self.admission_signals)
        self.cleanup_specs = dict(self.cleanup_specs)
        self.start_failures = set(self.start_failures)
        self.log_failures = dict(self.log_failures)
        self.now = 0.0
        self.tick = 0
        self.active = 0
        self.max_active = 0
        self.admissions: list[Admission] = []
        self.cleanups: list[Cleanup] = []
        self.finished: list[str] = []
        self.completions: list[tuple[str, int]] = []
        self.forwards: list[tuple[int, int]] = []
        self.clock = FakeClock(self)
        # The store is bound to the fixed directory before its scripted read
        # failures are named, because naming them asks the store where a log
        # lives.
        self.logs = FakeLogStore(directory=str(LOG_DIRECTORY))
        self.logs.failures = {
            self.log_path_for(target): error
            for target, error in self.log_failures.items()
        }
        self.environment = FakeEnvironment()
        self.signals = FakeSignalRegistrar()
        self.script = SignalScript(
            deliver=self.signals.deliver,
            interrupt_ticks=self.interrupt_ticks,
            admission_signals=self.admission_signals,
        )
        # Aliases, so a test reads the delivery record without reaching through
        # the script that owns it.
        self.delivered_signals = self.script.delivered_signals
        self.delivered_ticks = self.script.delivered_ticks
        self.report = FakeReporter()
        self.telemetry = RecordingTelemetry()
        self.processes = FakeProcessPlatform(self)
        self.runtime = SchedulerRuntime(
            clock=self.clock,
            processes=self.processes,
            logs=self.logs,
            environment=self.environment,
            signals=self.signals,
            report=self.report,
            telemetry=self.telemetry,
        )
        self._children: dict[int, FakeChild] = {}
        self._live: set[FakeChild] = set()
        self._next_pid = 1000

    def config(self, *, run_suffix: str = "simulated-run") -> RunnerConfig:
        """Return a configuration that schedules this simulation's targets.

        Returns
        -------
        RunnerConfig
            Configuration bound to the simulated job limit and targets.
        """
        return RunnerConfig(
            jobs=self.jobs,
            run_suffix=run_suffix,
            make="make",
            targets=tuple(self.targets),
        )

    def run(self) -> int:
        """Run the scheduler against this simulation.

        Returns
        -------
        int
            Exit status the scheduler reported.
        """
        return run_scenarios(self.config(), self.runtime)

    def spec_for(self, ordinal: int) -> ScenarioSpec:
        """Return the scripted process behind *ordinal*.

        Returns
        -------
        ScenarioSpec
            Scripted process for the scenario at *ordinal*.
        """
        return self.specs[ordinal]

    def advance(self, seconds: float) -> None:
        """Advance simulated time, one tick at a time, delivering signals."""
        for _ in range(max(round(seconds / TICK_SECONDS), 1)):
            self.now += TICK_SECONDS
            self.tick += 1
            self.script.advance_to(self.tick)

    def start_child(
        self,
        command: ScenarioCommand,
        output: typ.IO[bytes],
    ) -> FakeChild:
        """Record and start one simulated child.

        Parameters
        ----------
        command:
            Command naming the target the child runs and the instance identity
            it carries.
        output:
            Stream the child writes its retained log through.

        Returns
        -------
        FakeChild
            Handle for the started child.

        Raises
        ------
        OSError
            If the target was scripted as unstartable.
        """
        target, suffix = command.target, command.suffix
        if target in self.start_failures:
            message = f"unable to start {target}"
            raise OSError(message)
        is_cleanup = target.startswith(CLEANUP_TARGET_PREFIX)
        cleanup = self.cleanup_specs.get(target) if is_cleanup else None
        spec = ScenarioSpec() if is_cleanup else self._spec_for_target(target)
        child = FakeChild(
            self,
            pid=self._next_pid,
            target=target,
            suffix=suffix,
            started_tick=self.tick,
            spec=spec,
            cleanup=cleanup,
            stream=output,
        )
        self._next_pid += 1
        self._children[child.pid] = child
        if not is_cleanup:
            ordinal = self.targets.index(target)
            self.admissions.append(
                Admission(
                    target=target,
                    ordinal=ordinal,
                    suffix=suffix,
                    tick=self.tick,
                )
            )
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self._live.add(child)
            self.script.record_admission(ordinal, self.tick)
        return child

    def register_stop(self, child: FakeChild) -> None:
        """Retire a scenario child from the live-concurrency count."""
        self._live.discard(child)
        self.active = len(self._live)

    def record_cleanup(self, child: FakeChild, outcome: Outcome) -> None:
        """Record one completed cleanup process."""
        self.cleanups.append(
            Cleanup(
                target=child.target,
                suffix=child.suffix,
                ordinal=self._cleanup_ordinal(child.target),
                tick=self.tick,
                outcome=outcome,
            )
        )

    def admitted_targets(self) -> list[str]:
        """Return the targets admission started, in admission order.

        Returns
        -------
        list[str]
            Admission order for the run.
        """
        return [admission.target for admission in self.admissions]

    def killed_targets(self) -> set[str]:
        """Return targets whose child was terminated by a forwarded signal.

        Returns
        -------
        set[str]
            Targets whose process group received a signal while it was running.
        """
        return {
            child.target
            for child in self._children.values()
            if (child.returncode or 0) < 0
        }

    def log_path_for(self, target: str) -> str:
        """Return the retained log location the scheduler asks for *target*.

        The location comes from the same store the scheduler writes through, so
        a test that scripts a log failure names a location the scheduler will
        really ask for rather than guessing at the naming rules.

        Returns
        -------
        str
            Location of the scenario's retained log under the simulated
            directory.
        """
        return self.logs.path_for(bounded_identifier(target))

    def log_text(self, target: str) -> str:
        """Return the retained log of a scheduled *target*.

        Returns
        -------
        str
            Contents of the scenario's retained log.
        """
        return self.logs.read_log(self.log_path_for(target))

    def suffix_of(self, target: str) -> str:
        """Return the instance suffix exported for *target*.

        Returns
        -------
        str
            Suffix the scheduler assigned to the scenario.
        """
        return next(
            admission.suffix
            for admission in self.admissions
            if admission.target == target
        )

    def cleanups_for(self, cleanup_target: str) -> list[Cleanup]:
        """Return every cleanup recorded for *cleanup_target*.

        Returns
        -------
        list[Cleanup]
            Cleanups whose target is *cleanup_target*.
        """
        return [entry for entry in self.cleanups if entry.target == cleanup_target]

    @staticmethod
    def cleanup_target_for(target: str) -> str:
        """Return the cleanup target that maps to scenario *target*.

        Returns
        -------
        str
            Exact destroy target the scheduler must use for *target*.
        """
        return scenario_cleanup_target(target)

    def _spec_for_target(self, target: str) -> ScenarioSpec:
        """Return the scripted process for *target*.

        Returns
        -------
        ScenarioSpec
            Scripted process recorded at the target's scheduled position.
        """
        return self.specs[self.targets.index(target)]

    def _cleanup_ordinal(self, cleanup_target: str) -> int:
        """Return the scheduled position of the scenario a cleanup target maps to.

        Returns
        -------
        int
            Zero-based position of the owning scenario, or ``-1`` when the
            cleanup target maps to no scheduled scenario.
        """
        for ordinal, target in enumerate(self.targets):
            if scenario_cleanup_target(target) == cleanup_target:
                return ordinal
        return -1
