"""Schedule bounded Molecule scenario targets and report their results.

The scheduler owns admission, failure policy, and summary ordering. It performs
no I/O of its own: process launch, log retention, sleeping, interrupt
registration, reporting, and telemetry all arrive through an injected
:class:`~molecule_scenario_protocols.SchedulerRuntime`, which keeps every state
transition deterministic and fake-adapter testable.
"""

import dataclasses

from molecule_scenario_events import RunCounts, _RunServices
from molecule_scenario_outcomes import (
    _normalise_returncode,
    _record_missing_results,
    _record_start_failure,
    _ScenarioResult,
)
from molecule_scenario_policy import (
    RunnerConfig,
    ScenarioStartError,
    bounded_identifier,
)
from molecule_scenario_processes import _finish_scenario, _start_scenario
from molecule_scenario_protocols import SchedulerRuntime
from molecule_scenario_reporting import _print_summary
from molecule_scenario_signals import _SignalState
from molecule_scenario_telemetry import (
    Event,
    Outcome,
    RunCorrelatedTelemetry,
)

POLL_INTERVAL_SECONDS = 0.05


@dataclasses.dataclass(slots=True)
class _ScenarioRun:
    """Track the configuration, adapters, and progress of one scheduler run.

    Parameters
    ----------
    services:
        Run configuration and the injected infrastructure adapters.
    """

    services: _RunServices
    results: dict[str, _ScenarioResult] = dataclasses.field(default_factory=dict)
    signal_state: _SignalState = dataclasses.field(init=False)
    next_ordinal: int = 0
    active_high_water: int = 0
    first_failure: int | None = None

    def __post_init__(self) -> None:
        """Create the interrupt state bound to this run's adapters."""
        self.signal_state = _SignalState(
            self.services.runtime,
            self.services.config.jobs,
        )

    @property
    def config(self) -> RunnerConfig:
        """Validated configuration for this run.

        Returns
        -------
        RunnerConfig
            Configuration describing the targets and job limit.
        """
        return self.services.config

    @property
    def runtime(self) -> SchedulerRuntime:
        """Adapters this run performs its side effects through.

        Returns
        -------
        SchedulerRuntime
            Injected clock, process, log, signal, reporting, and telemetry
            adapters.
        """
        return self.services.runtime


def run_scenarios(
    config: RunnerConfig,
    runtime: SchedulerRuntime,
) -> int:
    """Run scenario targets within the configured concurrency bound.

    A scenario failure stops admission of queued work but lets active scenarios
    finish their normal cleanup. External interruption is forwarded to every
    active process group before the scheduler waits for them.

    Parameters
    ----------
    config:
        Validated scheduler configuration.
    runtime:
        Injected infrastructure adapters, already bound to the run's log
        directory. The scheduler never chooses its own: the command-line entry
        point builds the production runtime at the composition root, so a test
        can drive this function with fakes and nothing here reaches the
        operating system by default.

    Returns
    -------
    int
        Zero on success, the first scenario failure code, or ``128 + signal``
        after external interruption.
    """
    runtime.logs.create_directory()
    run = _ScenarioRun(
        _RunServices(config=config, runtime=_run_correlated(config, runtime))
    )
    started_at = runtime.clock.monotonic()
    run.services.runtime.telemetry.emit(
        run.services.run_event(
            Event.START,
            Outcome.START,
            counts=RunCounts(queue_depth=len(config.targets)),
        )
    )
    _supervise_scenarios(run)
    return _complete_run(run, started_at)


def _run_correlated(
    config: RunnerConfig,
    runtime: SchedulerRuntime,
) -> SchedulerRuntime:
    """Return *runtime* whose telemetry traces this run's identity.

    Every event of one run carries the bounded run identity, so a collector
    told about interleaved runs on a shared build host can group the records
    that belong to each other. The identity is stamped where the run is
    created rather than at every emission site, so no lifecycle helper can
    emit an uncorrelated record by omission.

    Returns
    -------
    SchedulerRuntime
        Runtime whose telemetry stamps the run identity onto every event.
    """
    return dataclasses.replace(
        runtime,
        telemetry=RunCorrelatedTelemetry(
            runtime.telemetry,
            bounded_identifier(config.run_suffix),
        ),
    )


def _supervise_scenarios(run: _ScenarioRun) -> None:
    """Run the scheduler loop while forwarding signals to active scenarios."""
    previous_handlers = run.runtime.signals.install(run.signal_state.handle)
    try:
        _drain_scenarios(run)
    finally:
        run.runtime.signals.restore(previous_handlers)


def _drain_scenarios(run: _ScenarioRun) -> None:
    """Advance the scheduler until every scenario finishes or it must stop."""
    while _has_work(run):
        run.signal_state.drain_pending()
        if _advance_scheduler(run):
            break


def _has_work(run: _ScenarioRun) -> bool:
    """Return whether any scenario is still queued or running.

    Returns
    -------
    bool
        ``True`` while admission or active children remain.
    """
    return run.next_ordinal < len(run.config.targets) or bool(run.signal_state.active)


def _complete_run(run: _ScenarioRun, started_at: float) -> int:
    """Record unstarted work, print the summary, and return the final status.

    Returns
    -------
    int
        Zero on success, the first failure code, or ``128 + signal``.
    """
    # A signal handled after the supervision loop's last pass still owes its
    # events, and they must precede the run outcome they explain.
    run.signal_state.drain_pending()
    _record_missing_results(
        run.services,
        run.signal_state.signum,
        run.results,
    )
    _print_summary(run.runtime, run.config, run.results)
    run.runtime.telemetry.emit(
        run.services.run_event(
            Event.FINISH,
            _run_outcome(run),
            counts=RunCounts(
                elapsed_ms=run.services.elapsed_since(started_at),
                queue_depth=len(run.config.targets) - run.next_ordinal,
                active_high_water=run.active_high_water,
            ),
        )
    )
    return _final_status(run)


def _run_outcome(run: _ScenarioRun) -> Outcome:
    """Return the fixed telemetry outcome for the completed run.

    Returns
    -------
    Outcome
        ``cancel`` after interruption, ``failure`` after a scenario failure,
        otherwise ``success``.
    """
    if run.signal_state.signum is not None:
        return Outcome.CANCEL
    if run.first_failure is not None:
        return Outcome.FAILURE
    return Outcome.SUCCESS


def _final_status(run: _ScenarioRun) -> int:
    """Return the exit status for the completed run.

    Returns
    -------
    int
        ``128 + signal`` after interruption, otherwise the first failure code.
    """
    if run.signal_state.signum is not None:
        return 128 + run.signal_state.signum
    return run.first_failure or 0


def _is_terminal(run: _ScenarioRun) -> bool:
    """Return whether the run has a failure or interruption to report.

    Returns
    -------
    bool
        ``True`` once a scenario failed or an interruption was received.
    """
    return run.first_failure is not None or run.signal_state.signum is not None


def _merge_failure(run: _ScenarioRun, failure: int | None) -> None:
    """Record *failure* when no earlier scenario failure was seen."""
    if run.first_failure is None:
        run.first_failure = failure


def _wait_for_children(run: _ScenarioRun, *, completed: bool) -> None:
    """Yield the CPU while active children have not reported completion."""
    if not completed and run.signal_state.active:
        run.runtime.clock.sleep(POLL_INTERVAL_SECONDS)


def _admit_while_healthy(run: _ScenarioRun) -> None:
    """Admit queued scenarios while no failure or interruption occurred."""
    if _is_terminal(run):
        return
    _merge_failure(run, _admit_scenarios(run))


def _advance_scheduler(run: _ScenarioRun) -> bool:
    """Advance one scheduler iteration and report whether it should stop.

    Returns
    -------
    bool
        ``True`` when no active children remain and the run must stop.
    """
    _admit_while_healthy(run)
    completed, completed_failure = _collect_completed(run)
    _merge_failure(run, completed_failure)
    _wait_for_children(run, completed=completed)
    return not run.signal_state.active and _is_terminal(run)


def _has_free_slot(run: _ScenarioRun) -> bool:
    """Return whether admission can start another queued scenario.

    Returns
    -------
    bool
        ``True`` while targets remain and a worker slot is free.
    """
    return run.next_ordinal < len(run.config.targets) and (
        len(run.signal_state.active) < run.config.jobs
    )


def _admit_one(run: _ScenarioRun, ordinal: int) -> bool:
    """Start the scenario at *ordinal* and report whether it started.

    Returns
    -------
    bool
        ``False`` when the scenario process could not be started.
    """
    target = run.config.targets[ordinal]
    try:
        scenario = _start_scenario(run.services, target, ordinal)
    except ScenarioStartError as error:
        # The failed scenario is named by the error rather than by the target
        # read above, so the recorded result and its log cannot disagree.
        run.results[error.target] = _record_start_failure(run.services, ordinal, error)
        return False
    run.signal_state.active[scenario.process.pid] = scenario
    run.active_high_water = max(run.active_high_water, len(run.signal_state.active))
    run.signal_state.forward_pending(scenario)
    return True


def _admit_scenarios(run: _ScenarioRun) -> int | None:
    """Fill free worker slots, stopping if a child cannot be started.

    A signal is handled at an arbitrary bytecode boundary, so the terminal
    state is re-read before each admission rather than once before the burst:
    an interruption that arrives mid-burst otherwise lets every remaining slot
    start a child that is signalled and destroyed immediately, each at the cost
    of a full container lifecycle. The re-read narrows that window instead of
    closing it — a signal can still arrive between the check and the spawn —
    but a child admitted after an interruption is already covered, because
    ``forward_pending`` signals a process group registered after the signal.

    Returns
    -------
    int | None
        ``127`` when a scenario process could not be started, otherwise
        ``None``.
    """
    while _has_free_slot(run):
        if _is_terminal(run):
            return None
        if not _admit_one(run, run.next_ordinal):
            return 127
        run.next_ordinal += 1
    return None


def _finish_one(run: _ScenarioRun, process_id: int) -> _ScenarioResult:
    """Finish one terminal child and publish its result.

    Returns
    -------
    _ScenarioResult
        The finished scenario result.
    """
    scenario = run.signal_state.active.pop(process_id)
    result = _finish_scenario(
        run.services,
        scenario,
        interruption_signal=run.signal_state.signum,
    )
    run.results[result.target] = result
    return result


def _record_first_failure(
    first_failure: int | None,
    result: _ScenarioResult,
) -> int | None:
    """Return the first non-zero normalised return code seen so far.

    Returns
    -------
    int | None
        The existing failure, or this result's normalised return code.
    """
    if first_failure is not None or not result.returncode:
        return first_failure
    return _normalise_returncode(result.returncode)


def _collect_completed(run: _ScenarioRun) -> tuple[bool, int | None]:
    """Collect terminal children and return the first observed failure.

    Returns
    -------
    tuple[bool, int | None]
        Whether any child completed and the first failure code, if any.
    """
    completed_processes = run.signal_state.completed_process_ids()
    first_failure: int | None = None
    for process_id in completed_processes:
        result = _finish_one(run, process_id)
        first_failure = _record_first_failure(first_failure, result)
    return bool(completed_processes), first_failure
