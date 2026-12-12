"""Pin how one bounded telemetry subject is built.

The scheduler tests drive lifecycle events through a simulated run, and
:mod:`test_molecule_scenario_telemetry` pins the schema those events must
satisfy. These tests sit between the two: they build subjects with the single
builder every process event goes through, straight from a scripted clock, so
the configured worker limit, the duration measured across the injected clock,
and the absent-measurement case are pinned on their own — states a real run
cannot be made to reach deterministically.

The production caller's use of that builder is asserted where the run is
driven, not here: `scripts/tests/test_molecule_scenario_validation.py` sends a
path-bearing target through `run_scenarios` and reads the emitted events, and
the scheduler examples group their events by operation label.

They live here rather than beside the schema tests because this repository caps
a Python module at 400 lines, which that module and these fakes would together
have crossed.
"""

import collections.abc as cabc
import dataclasses
import typing as typ

import molecule_scenario_events as events
from molecule_scenario_policy import RunnerConfig, ScenarioCommand
from molecule_scenario_protocols import ChildProcess, SchedulerRuntime
from molecule_scheduler_fake_logs import FakeLogStore
from molecule_scheduler_fakes import (
    FakeEnvironment,
    FakeReporter,
    FakeSignalRegistrar,
    RecordingTelemetry,
)

SCENARIO_TARGET = "molecule-scenario-packages-rocky10"
WORKER_LIMIT = 3
EXIT_STATUS = 7


@dataclasses.dataclass(slots=True)
class _ScriptedClock:
    """Report scripted monotonic readings so elapsed times are exact.

    The last reading is held, so a test scripts the passage of time once and
    every later call sees it; a subject then measures exactly the duration the
    test scripted.

    Parameters
    ----------
    readings:
        Clock readings returned in order, the last one repeating.
    """

    readings: list[float]

    def monotonic(self) -> float:
        """Return the next scripted reading, holding the last one.

        Returns
        -------
        float
            Reading the test scripted for this call.
        """
        if len(self.readings) > 1:
            self.readings.pop(0)
        return self.readings[0]

    def sleep(self, seconds: float) -> None:
        """Ignore the requested wait: no subject builder suspends a run."""


@dataclasses.dataclass(frozen=True, slots=True)
class _UnusedProcesses:
    """Refuse to start a process, because building a subject starts none."""

    def start(
        self,
        command: ScenarioCommand,
        environment: cabc.Mapping[str, str],
        output: typ.IO[bytes],
    ) -> ChildProcess:
        """Report that assembling a subject must not start a process.

        Raises
        ------
        AssertionError
            Always, because assembling a subject is a pure construction step.
        """
        message = "building a telemetry subject must not start a process"
        del command, environment, output
        raise AssertionError(message)


def _services(*readings: float, jobs: int = WORKER_LIMIT) -> events._RunServices:
    """Return subject-building services over a scripted clock.

    The clock is the only adapter a subject builder reads, so it is the only
    one scripted here; every other adapter is a recording fake that nothing
    reaches.

    Parameters
    ----------
    readings:
        Monotonic readings the injected clock returns, in order.
    jobs:
        Configured worker limit each subject must report.

    Returns
    -------
    events._RunServices
        Configuration and adapters for one subject-building case.
    """
    runtime = SchedulerRuntime(
        clock=_ScriptedClock(list(readings)),
        processes=_UnusedProcesses(),
        logs=FakeLogStore(),
        environment=FakeEnvironment(),
        signals=FakeSignalRegistrar(),
        report=FakeReporter(),
        telemetry=RecordingTelemetry(),
    )
    config = RunnerConfig(
        jobs=jobs,
        run_suffix="subject-run",
        make="make",
        targets=(SCENARIO_TARGET,),
    )
    return events._RunServices(config=config, runtime=runtime)


def test_process_subject_reports_the_configured_worker_limit() -> None:
    """The one builder must carry the run's worker limit, not a default."""
    services = _services(1000.0, jobs=5)

    subject = services.process_subject(events._ProcessSpan(SCENARIO_TARGET, 0))

    assert subject.worker_limit == 5, (
        "a subject must report the configured worker limit"
    )


def test_process_subject_names_the_scenario_a_cleanup_belongs_to() -> None:
    """A cleanup subject must carry the scenario it tears down as its parent."""
    services = _services(1000.0)
    cleanup_target = "molecule-cleanup-packages-rocky10"

    subject = services.process_subject(
        events._ProcessSpan(cleanup_target, 0, SCENARIO_TARGET)
    )

    assert subject.parent == SCENARIO_TARGET, (
        "a cleanup subject must name the scenario it belongs to"
    )
    assert subject.identity == cleanup_target, (
        "a cleanup subject must still identify the destroy target it reports"
    )


def test_process_subject_reports_no_measurements_before_it_finishes() -> None:
    """A start-shaped subject must omit the finish-only measurements."""
    services = _services(1000.0, 1000.5)

    subject = services.process_subject(events._ProcessSpan(SCENARIO_TARGET, 0))

    assert (subject.elapsed_ms, subject.returncode) == (None, None), (
        "an unmeasured lifecycle point must report neither duration nor status"
    )


def test_process_subject_measures_elapsed_time_with_the_injected_clock() -> None:
    """A finish-shaped subject must report the clocked duration and status."""
    services = _services(1000.0, 1001.25)

    subject = services.process_subject(
        events._ProcessSpan(SCENARIO_TARGET, 1),
        started_at=1000.0,
        returncode=EXIT_STATUS,
    )

    assert (subject.elapsed_ms, subject.returncode) == (1250, EXIT_STATUS), (
        "a finish subject must carry the measured duration and exit status"
    )


def test_process_subject_clamps_a_backwards_clock_reading_to_zero() -> None:
    """A clock that appears to run backwards must not report a negative time."""
    services = _services(1000.0, 999.5)

    subject = services.process_subject(
        events._ProcessSpan(SCENARIO_TARGET, 0),
        started_at=1000.0,
        returncode=0,
    )

    assert subject.elapsed_ms == 0, (
        "an elapsed duration must never be reported as negative"
    )
