"""Start, finish, and clean up individual Molecule scenario processes.

Every infrastructure effect — starting a child, opening a log, reading the
clock, forwarding a signal — is performed through an injected
:class:`~molecule_scenario_protocols.SchedulerRuntime`, so the lifecycle logic in
this module is deterministic and can be driven by fake adapters.
"""

import dataclasses

from molecule_scenario_events import _process_event, _ProcessSpan, _RunServices
from molecule_scenario_outcomes import _scenario_status, _ScenarioResult
from molecule_scenario_policy import (
    ScenarioStartError,
    bounded_identifier,
    scenario_cleanup_target,
    scenario_command,
)
from molecule_scenario_protocols import ChildProcess, LogSink
from molecule_scenario_telemetry import (
    Event,
    Operation,
    Outcome,
    status_outcome,
)

# Accepted cleanup contract: teardown must be bounded, because the explicit
# destroy child leads its own session, so a later interrupt cannot reach it and
# a hung destroy would otherwise block the scheduler forever.
#
# The budget is deliberately generous. `molecule destroy` removes containers,
# networks, and volumes for one scenario, and a loaded container runtime can
# take minutes to release a Podman rootless network. The price of generosity is
# that `_finish_scenario` runs cleanup sequentially while it finishes one
# scenario, so a wedged destroy delays the run by up to this budget per failed
# or cancelled scenario. That trade is accepted here: a delayed gate is
# recoverable, whereas an unbounded wait is not.
CLEANUP_TIMEOUT_SECONDS = 600.0
CLEANUP_TIMEOUT_RETURNCODE = 124


@dataclasses.dataclass(slots=True)
class _ActiveScenario:
    """Track one active child and its retained log."""

    target: str
    ordinal: int
    process: ChildProcess
    log: LogSink
    started_at: float


@dataclasses.dataclass(frozen=True, slots=True)
class _CleanupAttempt:
    """Track one destroy attempt so every exit path reports it once.

    Parameters
    ----------
    services:
        Configuration and adapters the run is performed through.
    target:
        Exact destroy target this attempt runs.
    scenario:
        Scenario whose instance the destroy target tears down.
    started_at:
        Clock reading taken when the attempt began.
    """

    services: _RunServices
    target: str
    scenario: _ActiveScenario
    started_at: float

    def finish(self, outcome: Outcome, returncode: int) -> int:
        """Report the attempt's bounded finish event and return *returncode*.

        Returns
        -------
        int
            The status the scheduler reports for this destroy attempt.
        """
        self.services.runtime.telemetry.emit(
            _process_event(
                Event.FINISH,
                outcome,
                Operation.CLEANUP,
                self.services.process_subject(
                    _ProcessSpan(
                        self.target,
                        self.scenario.ordinal,
                        self.scenario.target,
                    ),
                    started_at=self.started_at,
                    returncode=returncode,
                ),
            )
        )
        return returncode


def _start_scenario(
    services: _RunServices,
    target: str,
    ordinal: int,
) -> _ActiveScenario:
    """Start one private Make target in an isolated process group.

    Returns
    -------
    _ActiveScenario
        Tracking record for the started child process.

    Raises
    ------
    ScenarioStartError
        If the child process cannot be started. The launch failure is
        translated from the adapter's :class:`OSError` here, carrying the
        target and the adapter's reason as attributes, so opening the log above
        stays outside the translation and its own storage failure is never
        reported as a scenario that would not start.
    """
    config, runtime = services.config, services.runtime
    command = scenario_command(config, target, ordinal)
    log = runtime.logs.open_log(bounded_identifier(target))
    environment = runtime.environment.scenario_environment(command)
    try:
        # The active-scenario record owns the process until collection; a local
        # context manager would wait before the scheduler can admit peers.
        process = runtime.processes.start(command, environment, log.stream)
    except OSError as error:
        log.close()
        raise ScenarioStartError(target, str(error)) from error
    started_at = runtime.clock.monotonic()
    runtime.report.line(f"START  {target}  suffix={command.suffix}  log={log.path}")
    runtime.telemetry.emit(
        _process_event(
            Event.START,
            Outcome.START,
            Operation.SCENARIO,
            services.process_subject(_ProcessSpan(target, ordinal)),
        )
    )
    return _ActiveScenario(
        target=target,
        ordinal=ordinal,
        process=process,
        log=log,
        started_at=started_at,
    )


def _finish_scenario(
    services: _RunServices,
    scenario: _ActiveScenario,
    *,
    interruption_signal: int | None,
) -> _ScenarioResult:
    """Close a completed scenario log and describe its result.

    Returns
    -------
    _ScenarioResult
        Terminal state for the completed scenario.
    """
    runtime = services.runtime
    returncode = scenario.process.wait()
    cleanup_returncode = 0
    is_cancelled = interruption_signal is not None
    if is_cancelled or returncode != 0:
        cleanup_returncode = _cleanup_scenario(services, scenario)
    scenario.log.close()
    finished_at = runtime.clock.monotonic()
    duration = finished_at - scenario.started_at
    status = _scenario_status(
        returncode,
        is_cancelled=is_cancelled,
        cleanup_returncode=cleanup_returncode,
    )
    runtime.report.line(
        f"{status:<6} {scenario.target}  {duration:.1f}s  log={scenario.log.path}"
    )
    runtime.telemetry.emit(
        _process_event(
            Event.FINISH,
            status_outcome(status),
            Operation.SCENARIO,
            services.process_subject(
                _ProcessSpan(scenario.target, scenario.ordinal),
                started_at=scenario.started_at,
                returncode=returncode,
            ),
        )
    )
    return _ScenarioResult(
        target=scenario.target,
        status=status,
        returncode=returncode,
        duration=duration,
        log_path=scenario.log.path,
    )


def _cleanup_scenario(services: _RunServices, scenario: _ActiveScenario) -> int:
    """Run the matching explicit destroy target after abnormal termination.

    Returns
    -------
    int
        Cleanup process exit status, ``124`` when it exceeds
        ``CLEANUP_TIMEOUT_SECONDS``, or ``127`` when it cannot start.
    """
    config, runtime = services.config, services.runtime
    cleanup_target = scenario_cleanup_target(scenario.target)
    command = scenario_command(config, cleanup_target, scenario.ordinal)
    environment = runtime.environment.scenario_environment(command)
    scenario.log.write_text(f"\nExplicit cleanup: {cleanup_target}\n")
    started_at = runtime.clock.monotonic()
    attempt = _CleanupAttempt(services, cleanup_target, scenario, started_at)
    # A start event reports no elapsed time, exactly as the scenario start event
    # does; the duration belongs to the finish event alone.
    runtime.telemetry.emit(
        _process_event(
            Event.START,
            Outcome.START,
            Operation.CLEANUP,
            services.process_subject(
                _ProcessSpan(cleanup_target, scenario.ordinal, scenario.target)
            ),
        )
    )
    try:
        # The cleanup child leads its own process group, so the bounded wait
        # below must kill that group rather than just the make process.
        cleanup = runtime.processes.start(
            command,
            environment,
            scenario.log.stream,
        )
    except OSError as error:
        scenario.log.write_text(f"Cleanup could not start: {error}\n")
        return attempt.finish(Outcome.FAILURE, 127)
    return _finish_cleanup(attempt, cleanup)


def _finish_cleanup(attempt: _CleanupAttempt, child: ChildProcess) -> int:
    """Wait for one started destroy target and report its bounded outcome.

    Returns
    -------
    int
        The destroy target's exit status, or ``124`` when it exceeded
        ``CLEANUP_TIMEOUT_SECONDS`` and its process group was killed.

    Notes
    -----
    The attempt already records the cleanup target, the scenario it tears down,
    and the clock reading taken when it started, so the wait receives that
    record rather than repeating its four values as separate arguments: this
    repository caps a callable at four arguments, and the child would be the
    fifth. Recording the attempt before the process starts is also what lets
    every exit path report exactly once.
    """
    returncode = child.wait_or_kill(CLEANUP_TIMEOUT_SECONDS)
    if returncode is None:
        attempt.scenario.log.write_text(
            f"Cleanup exceeded {CLEANUP_TIMEOUT_SECONDS:.0f}s and was killed.\n"
        )
        return attempt.finish(Outcome.TIMEOUT, CLEANUP_TIMEOUT_RETURNCODE)
    outcome = Outcome.SUCCESS if returncode == 0 else Outcome.FAILURE
    return attempt.finish(outcome, returncode)
