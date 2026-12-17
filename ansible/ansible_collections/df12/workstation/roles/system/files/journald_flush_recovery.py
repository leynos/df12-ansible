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
import enum
import os
import re
import subprocess  # noqa: S404  # ruff: ignore[suspicious-subprocess-import]
import sys
import syslog
import time
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

TAG = "journald-flush-recovery"
KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB
SIZE_PATTERN = re.compile(r"\A\s*(\d+)([KMGTPE]?)\s*\Z")
UNITS = {
    "": 1,
    "K": KIB,
    "M": MIB,
    "G": GIB,
    "T": 1024 * GIB,
    "P": 1024**5,
    "E": 1024**6,
}
DEFAULT_MAX_FILE_SIZE = 128 * MIB
DEFAULT_KEEP_FREE_CAP = 4 * GIB
FLUSH_TIMEOUT_SECONDS = 1800.0
QUERY_TIMEOUT_SECONDS = 30.0
RESTART_POLLS = 10
ERROR, NOTICE, INFO = 3, 5, 6
SETTLED_BOOT_FLUSH_STATES = frozenset({"active", "failed"})


def parse_size(text: str) -> int:
    """Convert a journald size such as ``100G`` to bytes.

    Parameters
    ----------
    text : str
        Digits with an optional ``K``, ``M``, ``G``, ``T``, ``P`` or ``E``
        binary suffix. A bare number is bytes.

    Returns
    -------
    int
        The size in bytes.

    Raises
    ------
    ValueError
        If *text* is not in that grammar.
    """
    match = SIZE_PATTERN.match(text)
    if match is None:
        message = f"invalid size {text!r}"
        raise ValueError(message)
    return int(match.group(1)) * UNITS[match.group(2)]


def format_size(size: int) -> str:
    """Return *size* in the largest binary unit that keeps it above one.

    Parameters
    ----------
    size : int
        A size in bytes.

    Returns
    -------
    str
        For example ``1.5 GiB``.
    """
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < KIB:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= KIB
    return f"{value:.1f} TiB"


@dataclasses.dataclass(frozen=True)
class Settings:
    """The effective journald settings the decision depends on."""

    storage: str
    keep_free: int
    file_size: int


def _journal_assignments(text: str) -> dict[str, str]:
    """Return the last ``[Journal]`` assignment of each key."""
    values: dict[str, str] = {}
    in_journal = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            in_journal = line == "[Journal]"
        elif in_journal and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def effective_settings(text: str, filesystem_bytes: int) -> Settings:
    """Work out the settings journald runs with from ``cat-config`` output.

    Parameters
    ----------
    text : str
        The output of ``systemd-analyze cat-config systemd/journald.conf``,
        in which a later assignment overrides an earlier one.
    filesystem_bytes : int
        The size of the journal's file system, for journald's default reserve
        of 15%, at most 4G.

    Returns
    -------
    Settings
        Storage mode, reserve and file size, with journald's defaults for any
        that are unset or empty.
    """
    values = _journal_assignments(text)
    keep_free = values.get("SystemKeepFree") or ""
    file_size = values.get("SystemMaxFileSize") or ""
    return Settings(
        storage=(values.get("Storage") or "auto").lower(),
        keep_free=(
            parse_size(keep_free)
            if keep_free
            else min(filesystem_bytes * 15 // 100, DEFAULT_KEEP_FREE_CAP)
        ),
        file_size=parse_size(file_size) if file_size else DEFAULT_MAX_FILE_SIZE,
    )


class Action(enum.Enum):
    """What the script should do about what it observed."""

    IDLE = "nothing: journald is not in the memory-only state"
    BACKOFF = "nothing: an earlier attempt failed recently"
    WAIT = "wait for room, already noted"
    NOTE_WAIT = "wait for room, and say so once"
    FLUSH = "flush"
    SHED = "shed the oldest archived runtime files, then flush"
    REFUSE = "refuse: the flush could outlast journald's watchdog"


@dataclasses.dataclass(frozen=True)
class Observation:
    """Everything the decision depends on, gathered before deciding."""

    storage: str
    journal_dir_exists: bool
    flushed: bool
    runtime_bytes: int
    free: int
    keep_free: int
    file_size: int
    boot_flush: str
    failure_age: float | None
    waiting_noted: bool


@dataclasses.dataclass(frozen=True)
class Policy:
    """The limits the operator chose."""

    max_runtime: int
    oversize: str
    backoff: float


@dataclasses.dataclass(frozen=True)
class Decision:
    """An action and the free space it needs."""

    action: Action
    required_free: int = 0


def _is_memory_only(observation: Observation) -> bool:
    """Say whether journald is configured for disk but writing only to ``/run``."""
    persistent = observation.storage == "persistent" or (
        observation.storage == "auto" and observation.journal_dir_exists
    )
    return (
        persistent
        and not observation.flushed
        and observation.runtime_bytes > 0
        # While the boot flush is pending, journald is meant to be in this
        # state, and that flush is the one to do it.
        and observation.boot_flush in SETTLED_BOOT_FLUSH_STATES
    )


def decide(observation: Observation, policy: Policy) -> Decision:
    """Choose an action.

    The room needed is the reserve, the runtime journal as it will be flushed
    and one new journal file. Resuming that high above the point where journald
    stopped (about one file) means a flush does not evict persistent logs and
    is not followed at once by another fall back.

    Parameters
    ----------
    observation : Observation
        The host's state.
    policy : Policy
        The operator's limits.

    Returns
    -------
    Decision
        The action, and the free space it needs.
    """
    if not _is_memory_only(observation):
        return Decision(Action.IDLE)
    if observation.failure_age is not None and observation.failure_age < policy.backoff:
        return Decision(Action.BACKOFF)
    shedding = policy.oversize == "shed"
    flushed_bytes = (
        min(observation.runtime_bytes, policy.max_runtime)
        if shedding
        else observation.runtime_bytes
    )
    required = observation.keep_free + flushed_bytes + observation.file_size
    if observation.free < required:
        waiting = Action.WAIT if observation.waiting_noted else Action.NOTE_WAIT
        return Decision(waiting, required)
    if observation.runtime_bytes > policy.max_runtime:
        return Decision(Action.SHED if shedding else Action.REFUSE, required)
    return Decision(Action.FLUSH, required)


@dataclasses.dataclass(frozen=True)
class Paths:
    """Where journald keeps its files, and where the script keeps its own."""

    runtime_root: Path
    persistent_dir: Path
    flag: Path
    state_dir: Path


@dataclasses.dataclass(frozen=True)
class Completed:
    """What a command reported."""

    returncode: int
    stdout: str = ""
    stderr: str = ""


def run_command(argv: list[str], timeout: float) -> Completed:
    """Run *argv* and capture its output; a missing tool or a timeout is a failure.

    Parameters
    ----------
    argv : list[str]
        The command and its arguments.
    timeout : float
        Seconds before the command is abandoned.

    Returns
    -------
    Completed
        Exit status and output; 127 when the tool is missing, 124 on timeout.
    """
    try:
        done = subprocess.run(  # noqa: S603  # ruff: ignore[subprocess-without-shell-equals-true]
            argv, capture_output=True, text=True, timeout=timeout, check=False
        )
    except FileNotFoundError:
        return Completed(127, stderr=f"{argv[0]}: not found")
    except subprocess.TimeoutExpired:
        return Completed(124, stderr=f"{argv[0]}: no answer after {timeout:.0f}s")
    return Completed(done.returncode, done.stdout, done.stderr)


def file_system_space(path: Path) -> tuple[int, int]:
    """Return available and total bytes of the file system holding *path*.

    Parameters
    ----------
    path : Path
        A path on the file system; a missing one is looked up through its
        nearest existing parent.

    Returns
    -------
    tuple[int, int]
        Bytes available to unprivileged users, and the file system's size.
    """
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    stats = os.statvfs(probe)
    return stats.f_bavail * stats.f_frsize, stats.f_blocks * stats.f_frsize


def emit_line(priority: int, text: str) -> None:
    """Log one line to the journal, and to the terminal when run from one.

    The line goes through ``syslog(3)``, not stdout. A flush that kills journald
    breaks the service's stdout stream to it, and the failure line is the one a
    person most needs to find; ``/dev/log`` is a socket systemd holds across the
    restart, so a line sent through it is delivered to the new journald.

    Parameters
    ----------
    priority : int
        The syslog priority: 3 error, 5 notice, 6 info.
    text : str
        The message, without the identifier.
    """
    syslog.openlog(TAG, 0, syslog.LOG_DAEMON)
    syslog.syslog(priority, text)
    if sys.stdout.isatty():
        sys.stdout.write(f"{TAG}: {text}\n")


@dataclasses.dataclass(frozen=True)
class Environment:
    """The host's files, tools, clock and log, replaceable in tests."""

    paths: Paths
    runner: cabc.Callable[[list[str], float], Completed] = run_command
    free_space: cabc.Callable[[Path], tuple[int, int]] = file_system_space
    now: cabc.Callable[[], float] = time.time
    emit: cabc.Callable[[int, str], None] = emit_line
    sleep: cabc.Callable[[float], None] = time.sleep


def _runtime_files(root: Path) -> list[Path]:
    """List the runtime journal files, active and archived."""
    return sorted(root.rglob("*.journal*")) if root.is_dir() else []


def _runtime_bytes(root: Path) -> int:
    """Sum the sizes of the runtime journal files."""
    return sum(path.stat().st_size for path in _runtime_files(root))


def _query(environment: Environment, *argv: str) -> Completed:
    """Run a short query command."""
    return environment.runner(list(argv), QUERY_TIMEOUT_SECONDS)


def _unit_property(environment: Environment, unit: str, name: str) -> str:
    """Return one property of a unit, or an empty string when it cannot be read."""
    done = _query(
        environment, "systemctl", "show", unit, f"--property={name}", "--value"
    )
    return done.stdout.strip() if done.returncode == 0 else ""


def _invocation_after(environment: Environment, before: str, *, failed: bool) -> str:
    """Return journald's invocation once it is active again.

    A flush that kills journald fails before systemd has restarted it, so after
    a failure this waits, up to ten seconds, for a new invocation to be active.
    After a success one read is enough.
    """
    unit = "systemd-journald.service"
    current = ""
    for _ in range(RESTART_POLLS):
        current = _unit_property(environment, unit, "InvocationID")
        active = _unit_property(environment, unit, "ActiveState") == "active"
        if active and current and (current != before or not failed):
            return current
        environment.sleep(1.0)
    return current


def _read_stamp(path: Path) -> float | None:
    """Read the time a stamp file recorded, or None when it is absent."""
    try:
        return float(path.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        return None


def _write_stamp(environment: Environment, name: str) -> None:
    """Record the current time in the stamp *name*."""
    state = environment.paths.state_dir
    state.mkdir(parents=True, exist_ok=True)
    (state / name).write_text(f"{environment.now()}\n", encoding="utf-8")


def _forget(environment: Environment, *names: str) -> None:
    """Remove stamps, whether or not they exist."""
    for name in names:
        (environment.paths.state_dir / name).unlink(missing_ok=True)


def _fail(environment: Environment, text: str) -> int:
    """Log a failure, start the back-off and return the failing exit status."""
    environment.emit(ERROR, f"FAILED: {text}")
    _write_stamp(environment, "failed")
    return 1


def observe(
    environment: Environment, settings: Settings, boot_flush: str
) -> Observation:
    """Gather the observation the decision needs.

    Parameters
    ----------
    environment : Environment
        The host.
    settings : Settings
        journald's effective settings.
    boot_flush : str
        The state of the boot-time flush service.

    Returns
    -------
    Observation
        The state of the host.
    """
    paths = environment.paths
    failed_at = _read_stamp(paths.state_dir / "failed")
    free, _ = environment.free_space(paths.persistent_dir)
    return Observation(
        storage=settings.storage,
        journal_dir_exists=paths.persistent_dir.is_dir(),
        flushed=paths.flag.exists(),
        runtime_bytes=_runtime_bytes(paths.runtime_root),
        free=free,
        keep_free=settings.keep_free,
        file_size=settings.file_size,
        boot_flush=boot_flush,
        failure_age=None if failed_at is None else environment.now() - failed_at,
        waiting_noted=(paths.state_dir / "waiting").exists(),
    )


def _shed(environment: Environment, policy: Policy) -> None:
    """Delete the oldest archived runtime files down to the limit, and say how much.

    ``--directory`` keeps ``journalctl`` to the runtime journal: without it the
    vacuum would also trim the persistent journal.
    """
    before = _runtime_bytes(environment.paths.runtime_root)
    for machine in sorted(
        p for p in environment.paths.runtime_root.iterdir() if p.is_dir()
    ):
        environment.runner(
            [
                "journalctl",
                f"--directory={machine}",
                f"--vacuum-size={policy.max_runtime}B",
            ],
            FLUSH_TIMEOUT_SECONDS,
        )
    lost = before - _runtime_bytes(environment.paths.runtime_root)
    if lost > 0:
        environment.emit(
            NOTICE,
            f"discarded {format_size(lost)} of the oldest archived runtime journal "
            f"files so the flush fits within {format_size(policy.max_runtime)}",
        )


def _flush_problem(
    environment: Environment, done: Completed, invocation: tuple[str, str]
) -> str | None:
    """Describe what went wrong with a flush, or return None when it worked."""
    problems: list[str] = []
    before, after = invocation
    if before and after and before != after:
        problems.append(
            "journald was restarted during the flush; it was most likely killed "
            "by its watchdog because the flush took too long"
        )
    if done.returncode != 0:
        detail = (
            done.stderr or done.stdout
        ).strip() or f"exit status {done.returncode}"
        problems.append(f"journalctl --flush failed: {detail}")
    elif not problems:
        if not environment.paths.flag.exists():
            problems.append("journald did not set its flushed flag")
        if _runtime_files(environment.paths.runtime_root):
            problems.append("the runtime journal is still in /run")
    return "; ".join(problems) or None


def _flush(environment: Environment, observation: Observation, policy: Policy) -> int:
    """Flush the runtime journal and report what happened."""
    invocation = _unit_property(environment, "systemd-journald.service", "InvocationID")
    started = environment.now()
    done = environment.runner(["journalctl", "--flush"], FLUSH_TIMEOUT_SECONDS)
    elapsed = environment.now() - started
    after = _invocation_after(environment, invocation, failed=done.returncode != 0)
    problem = _flush_problem(environment, done, (invocation, after))
    if problem is not None:
        return _fail(
            environment,
            f"{problem} (runtime journal was {format_size(observation.runtime_bytes)})",
        )
    _forget(environment, "failed", "waiting")
    free, _ = environment.free_space(environment.paths.persistent_dir)
    environment.emit(
        INFO,
        f"flushed {format_size(observation.runtime_bytes)} of runtime journal to "
        f"{environment.paths.persistent_dir} in {elapsed:.1f}s; journald had been "
        f"logging to memory only; {format_size(free)} free",
    )
    return 0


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
        _forget(environment, "failed", "waiting")
        return 0
    config = _query(
        environment, "systemd-analyze", "cat-config", "systemd/journald.conf"
    )
    if config.returncode != 0:
        detail = config.stderr.strip() or f"exit status {config.returncode}"
        return _fail(environment, f"cannot read the journald configuration: {detail}")
    _, total = environment.free_space(paths.persistent_dir)
    settings = effective_settings(config.stdout, total)
    boot_flush = _unit_property(
        environment, "systemd-journal-flush.service", "ActiveState"
    )
    observation = observe(environment, settings, boot_flush)
    decision = decide(observation, policy)
    if decision.action in {Action.FLUSH, Action.SHED}:
        if decision.action is Action.SHED:
            _shed(environment, policy)
            observation = dataclasses.replace(
                observation, runtime_bytes=_runtime_bytes(paths.runtime_root)
            )
        return _flush(environment, observation, policy)
    if decision.action is Action.REFUSE:
        return _fail(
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
        _write_stamp(environment, "waiting")
    return 0


@dataclasses.dataclass(frozen=True)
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
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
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
