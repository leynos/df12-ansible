"""Command line and composition root for the CodeGraph engine liveness check.

The role renders every option into the service's ``ExecStart``; nothing has a
default here, so a template that rendered an empty value fails loudly rather
than silently taking a value the operator never chose. :func:`main` is the one
place the decision in :mod:`codegraph_liveness.check` meets the real systemd,
socket, clock and state-file adapters. It writes the decision's outcome to the
journal and maps it to the process exit status.

Exit statuses
-------------
0
    The engine answered, the check was skipped, or the engine was restarted.
1
    The engine's state could not be read, so nothing was decided.
3
    The engine did not answer, but the restart budget for the window is spent.
4
    The engine did not answer, and either its restart failed or the restart
    could not be recorded (``history=unwritable``), so it was not attempted.
"""

from __future__ import annotations

import argparse
import functools
import pathlib
import time
import typing as typ

from .budget import FileHistory
from .check import (
    Boundaries,
    Clocks,
    Outcome,
    OutcomeKind,
    Settings,
    SkipReason,
    run,
)
from .exchange import probe_once
from .systemd import SystemdEngine, journal, outcome_line, run_command
from .telemetry import announce_restart, record_outcome, system_emitter

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from codegraph_telemetry.journal import Emitter


class Options(typ.NamedTuple):
    """The parsed command line: the decision's thresholds and its adapters' targets."""

    settings: Settings
    unit: str
    socket_path: str
    workspace: str
    state_path: pathlib.Path


def parse(argv: cabc.Sequence[str]) -> Options:
    """Parse the command line the role renders into ``ExecStart``.

    Every option is required, so a template that rendered an empty value fails
    here instead of silently taking a default the operator never chose.

    Parameters
    ----------
    argv : sequence[str]
        The command line, minus the program name.

    Returns
    -------
    Options
        The validated configuration.
    """
    parser = argparse.ArgumentParser(prog="codegraph-engine-liveness")
    for option, value_type in (
        ("--unit", str),
        ("--socket", str),
        ("--workspace", str),
        ("--timeout", float),
        ("--attempts", int),
        ("--retry-delay", float),
        ("--startup-grace", float),
        ("--max-restarts", int),
        ("--restart-window", float),
        ("--state", pathlib.Path),
    ):
        parser.add_argument(option, type=value_type, required=True)
    namespace = parser.parse_args(argv)
    out_of_range = [
        option
        for option, is_valid in (
            ("--timeout", namespace.timeout > 0),
            ("--attempts", namespace.attempts >= 1),
            ("--retry-delay", namespace.retry_delay >= 0),
            ("--startup-grace", namespace.startup_grace >= 0),
            ("--max-restarts", namespace.max_restarts >= 0),
            ("--restart-window", namespace.restart_window > 0),
        )
        if not is_valid
    ]
    if out_of_range:
        parser.error(f"out of range: {', '.join(out_of_range)}")
    settings = Settings(
        timeout=namespace.timeout,
        attempts=namespace.attempts,
        retry_delay=namespace.retry_delay,
        startup_grace=namespace.startup_grace,
        max_restarts=namespace.max_restarts,
        restart_window=namespace.restart_window,
    )
    return Options(
        settings, namespace.unit, namespace.socket, namespace.workspace, namespace.state
    )


def system_boundaries(options: Options, emitter: Emitter | None = None) -> Boundaries:
    """Wire the decision to the host's systemd, socket, clocks and state file.

    Parameters
    ----------
    options : Options
        The parsed command line.
    emitter : Emitter | None
        Where the pre-restart telemetry record goes, if anywhere.

    Returns
    -------
    Boundaries
        The production adapters for ``options``.
    """
    return Boundaries(
        engine=SystemdEngine(
            options.unit,
            run_command,
            time.monotonic,
            functools.partial(announce_restart, emitter),
        ),
        clocks=Clocks(time.monotonic, time.time, time.sleep),
        probe=functools.partial(probe_once, options.socket_path, options.workspace),
        history=FileHistory(options.state_path),
    )


EXIT_STATUSES = {
    OutcomeKind.HEALTHY: 0,
    OutcomeKind.SKIPPED: 0,
    OutcomeKind.RESTARTED: 0,
    OutcomeKind.RESTART_SUPPRESSED: 3,
    OutcomeKind.RESTART_FAILED: 4,
}
STATE_UNAVAILABLE_STATUS = 1


def exit_status(outcome: Outcome) -> int:
    """Map an outcome to the exit status documented for this module.

    A skip is a success, except when the unit could not be read: then nothing
    was decided, and the failed run is what tells the operator.

    Returns
    -------
    int
        The process exit status.
    """
    if outcome.skip_reason is SkipReason.STATE_UNAVAILABLE:
        return STATE_UNAVAILABLE_STATUS
    return EXIT_STATUSES[outcome.kind]


def main(argv: cabc.Sequence[str]) -> int:
    """Parse the command line, run one check and journal its outcome.

    Returns
    -------
    int
        The exit status documented for this module.
    """
    options = parse(argv)
    emitter = system_emitter()
    outcome = run(options.settings, system_boundaries(options, emitter))
    journal(outcome_line(outcome))
    record_outcome(emitter, outcome)
    if emitter is not None:
        emitter.close()
    return exit_status(outcome)
