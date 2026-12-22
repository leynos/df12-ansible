#!/usr/bin/env python3
"""Return journald to persistent storage after a low-space spell.

When journald cannot create a new system journal file because the file system
is too full, it opens a runtime journal under ``/run`` instead and deletes its
``/run/systemd/journal/flushed`` flag. It only looks for the system journal
again while that flag exists, so it never goes back to disk by itself, even
after space is freed. ``journalctl --flush`` is the supported way back.

This script, run from a timer, notices that state and flushes once there is
room. It is quiet unless it acts, waits for the first time, or fails.

Three limits keep the flush safe:

* The flush needs the reserve (``SystemKeepFree``), the runtime journal itself
  and one new journal file free, so journald does not vacuum persistent logs
  to make room and does not fall back again straight away. The threshold is
  deliberately far above the point where logging stopped.
* journald copies the runtime journal in one pass of its event loop and pings
  its watchdog (``WatchdogSec``, three minutes by default) only between passes.
  A flush that outlasts the watchdog gets journald killed and restarted. The
  copy time grows with the number of entries, which ``RuntimeMaxUse`` bounds, so
  a runtime journal above ``--max-runtime-size`` is refused, or shed down to
  that size by deleting its oldest archived files.
* A failed attempt is not repeated until ``--backoff-seconds`` have passed.

Every line it logs carries the syslog identifier ``journald-flush-recovery``.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import sys
from pathlib import Path

from journald_flush_actions import fail, observe, query, unit_property
from journald_flush_apply import flush
from journald_flush_host import INFO, NOTICE, Environment, Paths, config_command
from journald_flush_messages import (
    flush_failed,
    flushed,
    refusal,
    settling,
    shed_notice,
    still_oversize,
    waiting,
)
from journald_flush_policy import (
    SETTLE_SECONDS,
    Action,
    Decision,
    Observation,
    Policy,
    Settings,
    SizeError,
    decide,
    effective_settings,
    format_size,
    parse_size,
)
from journald_flush_runtime import shed
from journald_flush_store import StampError, forget, write_stamp

__all__ = [
    "SETTLE_SECONDS",
    "Action",
    "Decision",
    "Environment",
    "Observation",
    "Paths",
    "Policy",
    "Settings",
    "SizeError",
    "StampError",
    "decide",
    "effective_settings",
    "format_size",
    "main",
    "parse_arguments",
    "parse_size",
    "run",
]


def _shed_then_decide(
    environment: Environment, observation: Observation, policy: Policy
) -> tuple[Observation, Decision] | str:
    """Shed the oldest archived runtime files, then decide again on what is left.

    Returns
    -------
    tuple[Observation, Decision] | str
        The observation and decision after shedding, or the failure text when
        the vacuum failed or left the journal over the limit.
    """
    outcome = shed(environment, policy)
    if outcome.lost > 0:
        environment.emit(NOTICE, shed_notice(outcome.lost, outcome.after, policy))
    if outcome.problem is not None:
        return outcome.problem
    free, _ = environment.free_space(environment.paths.persistent_dir)
    observation = dataclasses.replace(
        observation, runtime_bytes=outcome.after, free=free
    )
    decision = decide(observation, policy)
    if decision.action in {Action.SHED, Action.REFUSE}:
        return still_oversize(outcome.after, policy)
    return observation, decision


def _flush(environment: Environment, observation: Observation) -> int:
    """Flush, then record the outcome: a back-off on failure, a line on success.

    Returns
    -------
    int
        0 when the flush worked; 1 otherwise.
    """
    result = flush(environment)
    if result.problem is not None:
        return fail(environment, flush_failed(result.problem, observation))
    forget(environment, "failed", "waiting", "room")
    free, _ = environment.free_space(environment.paths.persistent_dir)
    environment.emit(
        INFO, flushed(observation, result, (environment.paths.persistent_dir, free))
    )
    return 0


def _respond(
    environment: Environment,
    observation: Observation,
    policy: Policy,
    decision: Decision,
) -> int:
    """Act on a decision that needs no shedding.

    Returns
    -------
    int
        0 when nothing needed doing or the flush worked; 1 otherwise.
    """
    if decision.action is Action.FLUSH:
        return _flush(environment, observation)
    if decision.action is Action.START_SETTLE:
        environment.emit(NOTICE, settling(decision.required_free))
        write_stamp(environment, "room")
    if decision.action is Action.REFUSE:
        return fail(environment, refusal(observation, policy))
    if decision.action is Action.NOTE_WAIT:
        environment.emit(
            NOTICE,
            waiting(observation, decision, environment.paths.persistent_dir),
        )
        write_stamp(environment, "waiting")
    if decision.action in {Action.WAIT, Action.NOTE_WAIT}:
        forget(environment, "room")
    return 0


def _check(environment: Environment, policy: Policy) -> int:
    """Check journald's state and act on it; failures may raise.

    Returns
    -------
    int
        0 when nothing needed doing or the flush worked; 1 otherwise.
    """
    paths = environment.paths
    if environment.files.exists(paths.flag):
        forget(environment, "failed", "waiting", "room")
        return 0
    config = query(environment, config_command())
    if config.returncode != 0:
        detail = config.stderr.strip() or f"exit status {config.returncode}"
        return fail(environment, f"cannot read the journald configuration: {detail}")
    _, total = environment.free_space(paths.persistent_dir)
    settings = effective_settings(config.stdout, total)
    boot_flush = unit_property(
        environment, "systemd-journal-flush.service", "ActiveState"
    )
    observation = observe(environment, settings, boot_flush)
    decision = decide(observation, policy)
    if decision.action is Action.SHED:
        shed_result = _shed_then_decide(environment, observation, policy)
        if isinstance(shed_result, str):
            return fail(environment, shed_result)
        observation, decision = shed_result
    return _respond(environment, observation, policy, decision)


def run(environment: Environment, policy: Policy) -> int:
    """Check journald's state and act on it.

    This is the boundary: a file that cannot be read, a stamp or a setting that
    is not what it should be, are reported as a failure with a back-off, not as
    a traceback.

    Parameters
    ----------
    environment : Environment
        The host's files, tools, clock and log.
    policy : Policy
        The operator's limits.

    Returns
    -------
    int
        0 when nothing needed doing or the flush worked; 1 when the state could
        not be read, the flush was refused, or it failed.
    """
    try:
        return _check(environment, policy)
    except (OSError, ValueError) as error:
        return fail(
            environment, f"{type(error).__name__} while checking journald: {error}"
        )


@dataclasses.dataclass(frozen=True, slots=True)
class Arguments:
    """The parsed command line."""

    policy: Policy
    paths: Paths


def _size_argument(text: str) -> int:
    """Parse a size option for argparse.

    Returns
    -------
    int
        The size in bytes.

    Raises
    ------
    argparse.ArgumentTypeError
        If *text* is not in journald's size grammar.
    """
    try:
        return parse_size(text)
    except SizeError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def parse_arguments(argv: list[str] | None = None) -> Arguments:
    """Parse the command line.

    Parameters
    ----------
    argv : list[str] | None
        The arguments, or ``None`` to use ``sys.argv``.

    Returns
    -------
    Arguments
        The policy and the paths.
    """
    parser = argparse.ArgumentParser(
        description=(__doc__ or "").split("\n\n", maxsplit=1)[0]
    )
    parser.add_argument(
        "--max-runtime-size",
        type=_size_argument,
        default=parse_size("512M"),
        help="journald size grammar",
    )
    parser.add_argument("--oversize", choices=("refuse", "shed"), default="refuse")
    parser.add_argument("--backoff-seconds", type=int, default=3600)
    parser.add_argument("--runtime-root", type=Path, default=Path("/run/log/journal"))
    parser.add_argument("--machine-id-file", type=Path, default=Path("/etc/machine-id"))
    parser.add_argument("--persistent-dir", type=Path, default=Path("/var/log/journal"))
    parser.add_argument(
        "--flag", type=Path, default=Path("/run/systemd/journal/flushed")
    )
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path(
            os.environ.get("STATE_DIRECTORY") or "/var/lib/df12-journald-flush-recovery"
        ),
    )
    options = parser.parse_args(argv)
    return Arguments(
        policy=Policy(
            max_runtime=options.max_runtime_size,
            oversize=options.oversize,
            backoff=float(options.backoff_seconds),
        ),
        paths=Paths(
            runtime_root=options.runtime_root,
            persistent_dir=options.persistent_dir,
            flag=options.flag,
            state_dir=options.state_dir,
            machine_id_file=options.machine_id_file,
        ),
    )


def main(argv: list[str] | None = None) -> int:
    """Run the script.

    Parameters
    ----------
    argv : list[str] | None
        The arguments, or ``None`` to use ``sys.argv``.

    Returns
    -------
    int
        The exit status: 0 for success or nothing to do, 1 for a failure.
    """
    arguments = parse_arguments(argv)
    return run(Environment(paths=arguments.paths), arguments.policy)


if __name__ == "__main__":
    sys.exit(main())
