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

from journald_flush_actions import (
    fail,
    flush,
    forget,
    observe,
    query,
    runtime_bytes,
    shed,
    unit_property,
    write_stamp,
)
from journald_flush_host import NOTICE, Environment, Paths
from journald_flush_policy import (
    Action,
    Decision,
    Observation,
    Policy,
    Settings,
    decide,
    effective_settings,
    format_size,
    parse_size,
)

__all__ = [
    "Action",
    "Decision",
    "Environment",
    "Observation",
    "Paths",
    "Policy",
    "Settings",
    "decide",
    "effective_settings",
    "format_size",
    "main",
    "parse_arguments",
    "parse_size",
    "run",
]


def run(environment: Environment, policy: Policy) -> int:
    """Check journald's state and act on it.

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
    paths = environment.paths
    if paths.flag.exists():
        forget(environment, "failed", "waiting")
        return 0
    config = query(
        environment, "systemd-analyze", "cat-config", "systemd/journald.conf"
    )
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
    if decision.action in {Action.FLUSH, Action.SHED}:
        if decision.action is Action.SHED:
            shed(environment, policy)
            observation = dataclasses.replace(
                observation, runtime_bytes=runtime_bytes(paths.runtime_root)
            )
        return flush(environment, observation, policy)
    if decision.action is Action.REFUSE:
        return fail(
            environment,
            f"the runtime journal is {format_size(observation.runtime_bytes)}, which "
            f"exceeds the limit of {format_size(policy.max_runtime)}; flushing it "
            "could outlast journald's watchdog and get journald killed. Raise "
            "system_journald_flush_max_runtime_size or set "
            "system_journald_flush_oversize to shed",
        )
    if decision.action is Action.NOTE_WAIT:
        environment.emit(
            NOTICE,
            "journald is logging to memory only and persistent storage is "
            f"configured; waiting for {format_size(decision.required_free)} free on "
            f"{paths.persistent_dir}, have {format_size(observation.free)} "
            f"(SystemKeepFree {format_size(observation.keep_free)} + runtime "
            f"journal {format_size(observation.runtime_bytes)} + one journal file "
            f"{format_size(observation.file_size)})",
        )
        write_stamp(environment, "waiting")
    return 0


@dataclasses.dataclass(frozen=True, slots=True)
class Arguments:
    """The parsed command line."""

    policy: Policy
    paths: Paths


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
        "--max-runtime-size", default="512M", help="journald size grammar"
    )
    parser.add_argument("--oversize", choices=("refuse", "shed"), default="refuse")
    parser.add_argument("--backoff-seconds", type=int, default=3600)
    parser.add_argument("--runtime-root", type=Path, default=Path("/run/log/journal"))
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
            max_runtime=parse_size(options.max_runtime_size),
            oversize=options.oversize,
            backoff=float(options.backoff_seconds),
        ),
        paths=Paths(
            runtime_root=options.runtime_root,
            persistent_dir=options.persistent_dir,
            flag=options.flag,
            state_dir=options.state_dir,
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
