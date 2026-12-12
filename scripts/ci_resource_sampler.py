#!/usr/bin/env python3
"""Drive a background resource sampler across one long CI step.

Three subcommands make up the lifecycle. ``start`` spawns a detached sampler
and records its process id; ``run`` is that sampler's loop, writing one JSON
object per reading; ``stop`` ends it and reduces the readings to the figures a
sizing decision needs. Each is a single command, so a workflow step invokes it
without a shell fragment around it and the gate it brackets keeps its own step.

Every parameter may be supplied through the environment, so the job declares
the layout once and each step stays a bare invocation. A command-line value
wins over the environment, and the environment wins over the default.

The readings themselves live in :mod:`ci_resource_samples`.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import signal

# ruff: ignore[suspicious-subprocess-import] - the sampler is spawned as a
# detached child so it outlives the step that starts it.
import subprocess
import sys
import time
import typing as typ
from pathlib import Path

from ci_environment import environment_default
from ci_resource_samples import (
    DEFAULT_INTERVAL_SECONDS,
    SamplerError,
    load_samples,
    read_sample,
    summarise,
)
from ci_step_summary import ReportPublicationError, publish_report
from ci_subcommand import dispatch_subcommand

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = ["main"]

# How long ``stop`` waits for the sampler to write its final line and exit.
SHUTDOWN_TIMEOUT_SECONDS: typ.Final = 15.0
SHUTDOWN_POLL_SECONDS: typ.Final = 0.2
SAMPLES_ENV: typ.Final = "CI_SAMPLER_SAMPLES"
PID_ENV: typ.Final = "CI_SAMPLER_PID_FILE"
INTERVAL_ENV: typ.Final = "CI_SAMPLER_INTERVAL"
SUMMARY_ENV: typ.Final = "CI_SAMPLER_SUMMARY"
# The heading this script publishes under on a shared run summary page.
SUMMARY_HEADING: typ.Final = "Runner resources"


def _required_path(value: str | None, option: str) -> Path:
    """Return a path an invocation must supply.

    Parameters
    ----------
    value
        The resolved command-line or environment value.
    option
        The option name named in any error raised.

    Returns
    -------
    Path
        The supplied path.

    Raises
    ------
    SamplerError
        When neither the option nor its environment variable was supplied.
    """
    if not value:
        message = f"{option} is required"
        raise SamplerError(message)
    return Path(value)


def _sample_forever(
    samples_path: Path, interval: float, *, iterations: int | None = None
) -> None:
    """Write one reading per interval until signalled, or for a fixed count.

    Parameters
    ----------
    samples_path
        The JSON Lines file each reading is appended to.
    interval
        Seconds between readings.
    iterations
        Stop after this many readings. ``None`` samples until signalled, which
        is what the lifecycle uses; a bounded count exists for the tests.
    """
    stopping = False

    def _request_stop(_number: int, _frame: object) -> None:
        """Record that a termination signal arrived."""
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    samples_path.parent.mkdir(parents=True, exist_ok=True)

    def _wanted(written: int) -> bool:
        """Report whether another reading is still wanted.

        Parameters
        ----------
        written
            How many readings have been recorded so far.

        Returns
        -------
        bool
            ``True`` while no termination signal has arrived and the requested
            count, when one was given, is not yet reached.
        """
        if stopping:
            return False
        return iterations is None or written < iterations

    written = 0
    with samples_path.open("a", encoding="utf-8") as handle:
        while _wanted(written):
            handle.write(read_sample().as_json() + "\n")
            handle.flush()
            written += 1
            if not _wanted(written):
                break
            time.sleep(interval)


def _start(arguments: argparse.Namespace) -> int:
    """Spawn a detached sampler and record its process id.

    Parameters
    ----------
    arguments
        The parsed invocation.

    Returns
    -------
    int
        The process exit status.
    """
    samples_path = _required_path(arguments.samples, "--samples")
    pid_path = _required_path(arguments.pid_file, "--pid-file")
    samples_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    samples_path.write_text("", encoding="utf-8")
    # The sampler must outlive the step that starts it, so the child is
    # deliberately not managed by a context manager: leaving the block would
    # terminate the very process this subcommand exists to leave running.
    # ruff: ignore[subprocess-without-shell-equals-true] - the argument list
    # is built here from this module's own path and validated options.
    child = subprocess.Popen(  # pylint: disable=consider-using-with
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "run",
            "--samples",
            str(samples_path),
            "--interval",
            str(arguments.interval),
        ],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    pid_path.write_text(f"{child.pid}\n", encoding="utf-8")
    print(f"sampler started pid={child.pid} interval={arguments.interval}s")
    return 0


def _run(arguments: argparse.Namespace) -> int:
    """Sample until signalled.

    Parameters
    ----------
    arguments
        The parsed invocation.

    Returns
    -------
    int
        The process exit status.
    """
    _sample_forever(
        _required_path(arguments.samples, "--samples"),
        arguments.interval,
        iterations=arguments.iterations,
    )
    return 0


def _reap(pid: int) -> None:
    """Collect the sampler if this process is its parent.

    ``stop`` ordinarily runs in a different process from ``start``, so the
    sampler is reparented and the kernel reaps it. When both run in one
    process, an exited child stays a zombie whose process id still answers a
    liveness probe, which would make a stopped sampler look running.
    """
    # The sampler is not this process's child when start and stop run in
    # separate steps, which is the ordinary case; there is nothing to collect.
    with contextlib.suppress(ChildProcessError, OSError):
        os.waitpid(pid, os.WNOHANG)


def _terminate(pid: int) -> None:
    """Signal the sampler and wait for it to exit."""
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + SHUTDOWN_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        _reap(pid)
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(SHUTDOWN_POLL_SECONDS)


def _stop(arguments: argparse.Namespace) -> int:
    """End the sampler and report the run's figures.

    Parameters
    ----------
    arguments
        The parsed invocation.

    Returns
    -------
    int
        The process exit status.

    Raises
    ------
    SamplerError
        When the recorded process id is unreadable, which is a collection
        failure and must not read as an idle run.
    """
    samples_path = _required_path(arguments.samples, "--samples")
    pid_path = _required_path(arguments.pid_file, "--pid-file")
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError) as error:
        message = f"no sampler process id at {pid_path}: {error}"
        raise SamplerError(message) from error
    _terminate(pid)
    report = summarise(load_samples(samples_path)).as_text()
    return publish_report(
        report, destination=arguments.summary, heading=SUMMARY_HEADING
    )


def _parser() -> argparse.ArgumentParser:
    """Build the argument parser, defaulting every value from the environment.

    Returns
    -------
    argparse.ArgumentParser
        The configured parser.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="subcommand", required=True)
    interval_default = environment_default(INTERVAL_ENV)
    for name, handler in (("start", _start), ("run", _run), ("stop", _stop)):
        subcommand = subcommands.add_parser(name)
        subcommand.add_argument("--samples", default=environment_default(SAMPLES_ENV))
        subcommand.add_argument(
            "--interval",
            type=float,
            default=(
                float(interval_default)
                if interval_default
                else DEFAULT_INTERVAL_SECONDS
            ),
        )
        subcommand.add_argument("--iterations", type=int, default=None)
        subcommand.add_argument("--pid-file", default=environment_default(PID_ENV))
        subcommand.add_argument("--summary", default=environment_default(SUMMARY_ENV))
        subcommand.set_defaults(handler=handler)
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Run one lifecycle subcommand.

    Parameters
    ----------
    argv
        The command-line arguments, excluding the program name.

    Returns
    -------
    int
        The process exit status; non-zero when the sampler could not do its
        job, so a collection failure is visible rather than silent.
    """
    return dispatch_subcommand(
        lambda: _parser().parse_args(argv),
        errors=(SamplerError, ReportPublicationError),
        label="resource sampler",
    )


if __name__ == "__main__":
    raise SystemExit(main())
