"""Describe and record the outcome of each scheduled scenario.

A scenario ends in one of four ways: it passes, it fails, it is cancelled by an
interrupt, or its cleanup fails after an abnormal exit. Scenarios admission
never reached are recorded separately as ``SKIP`` or ``CANCEL`` so the summary
still covers every scheduled target.

The records live here, apart from the process lifecycle that produces them, so
the scheduler can reason about outcomes without importing process management.
"""

import contextlib
import dataclasses

from molecule_scenario_events import _process_event, _ProcessSpan, _RunServices
from molecule_scenario_policy import ScenarioStartError, bounded_identifier
from molecule_scenario_telemetry import (
    Event,
    Operation,
    Outcome,
    status_outcome,
)


@dataclasses.dataclass(frozen=True, slots=True)
class _ScenarioResult:
    """Describe the terminal state of one scheduled target."""

    target: str
    status: str
    returncode: int | None
    duration: float | None
    log_path: str


def _scenario_status(
    returncode: int,
    *,
    is_cancelled: bool,
    cleanup_returncode: int,
) -> str:
    """Return the display status for one completed scenario.

    Returns
    -------
    str
        One of ``PASS``, ``FAIL``, ``CANCEL``, or ``CLEANUP-FAIL``.
    """
    if cleanup_returncode != 0:
        return "CLEANUP-FAIL"
    if is_cancelled:
        return "CANCEL"
    return "PASS" if returncode == 0 else "FAIL"


def _retain_log(services: _RunServices, target: str, text: str) -> str:
    """Write diagnostic *text* for *target* and return the retained log's path.

    The sink is closed through :func:`contextlib.closing`, so a write that
    fails part-way through still releases the handle. The path stays readable
    after closure, so the caller can still say where the diagnostic lives.

    Parameters
    ----------
    services:
        Run configuration and adapters owning the log store.
    target:
        Scenario target the diagnostic describes.
    text:
        Text to retain in the log.

    Returns
    -------
    str
        Path of the retained log.

    Notes
    -----
    A log that cannot be opened or written propagates its :class:`OSError`
    unchanged, so the caller keeps a storage failure apart from a scenario
    that would not start.
    """
    with contextlib.closing(
        services.runtime.logs.open_log(bounded_identifier(target))
    ) as log:
        log.write_text(text)
        return log.path


def _record_start_failure(
    services: _RunServices,
    ordinal: int,
    error: ScenarioStartError,
) -> _ScenarioResult:
    """Retain a useful result when the child executable cannot start.

    The scenario and the reason are read from *error*'s own attributes rather
    than its message, so this boundary reports them without parsing text.

    Returns
    -------
    _ScenarioResult
        Failure result with a retained diagnostic log.
    """
    target = error.target
    log_path = _retain_log(
        services,
        target,
        f"Unable to start {target}: {error.reason}\n",
    )
    services.runtime.report.line(f"FAIL   {target}  not started  log={log_path}")
    services.runtime.telemetry.emit(
        _process_event(
            Event.FINISH,
            Outcome.FAILURE,
            Operation.SCENARIO,
            services.process_subject(_ProcessSpan(target, ordinal), returncode=127),
        )
    )
    return _ScenarioResult(target, "FAIL", 127, 0.0, log_path)


def _unstarted_status(interruption_signal: int | None) -> str:
    """Return the status recorded for scenarios admission never reached.

    Returns
    -------
    str
        ``CANCEL`` after interruption, otherwise ``SKIP``.
    """
    return "CANCEL" if interruption_signal is not None else "SKIP"


def _record_missing_results(
    services: _RunServices,
    interruption_signal: int | None,
    results: dict[str, _ScenarioResult],
) -> None:
    """Create retained logs for scenarios the scheduler never started."""
    status = _unstarted_status(interruption_signal)
    for ordinal, target in enumerate(services.config.targets):
        if target not in results:
            results[target] = _record_unstarted(services, target, ordinal, status)


def _record_unstarted(
    services: _RunServices,
    target: str,
    ordinal: int,
    status: str,
) -> _ScenarioResult:
    """Create a retained log for a scenario that admission did not start.

    Returns
    -------
    _ScenarioResult
        Skipped or cancelled result with a retained log.
    """
    log_path = _retain_log(
        services,
        target,
        f"{status}: {target} was not started by the scheduler.\n",
    )
    services.runtime.telemetry.emit(
        _process_event(
            Event.FINISH,
            status_outcome(status),
            Operation.SCENARIO,
            services.process_subject(_ProcessSpan(target, ordinal)),
        )
    )
    return _ScenarioResult(target, status, None, None, log_path)


def _normalise_returncode(returncode: int) -> int:
    """Convert a signal-style child status into a shell-compatible code.

    Returns
    -------
    int
        Positive exit status, mapping negative signal values to ``128 + n``.
    """
    return returncode if returncode > 0 else 128 + abs(returncode)
