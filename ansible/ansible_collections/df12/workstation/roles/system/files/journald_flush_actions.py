"""Acts on journald's state: observes the host, sheds, flushes and reports.

``journald_flush_policy`` decides; this module gathers the observation the
decision needs, runs the flush and checks what came of it. The host is reached
only through an ``Environment``.
"""

from __future__ import annotations

import typing as typ

from journald_flush_host import (
    ERROR,
    FLUSH_TIMEOUT_SECONDS,
    INFO,
    NOTICE,
    QUERY_TIMEOUT_SECONDS,
    Completed,
    Environment,
)
from journald_flush_policy import (
    Observation,
    Policy,
    Settings,
    format_size,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

RESTART_POLLS = 10


def _runtime_files(root: Path) -> list[Path]:
    """List the runtime journal files, active and archived.

    Returns
    -------
    list[Path]
        The files, sorted by name.
    """
    return sorted(root.rglob("*.journal*")) if root.is_dir() else []


def runtime_bytes(root: Path) -> int:
    """Sum the sizes of the runtime journal files.

    Returns
    -------
    int
        The total size in bytes.
    """
    return sum(path.stat().st_size for path in _runtime_files(root))


def query(environment: Environment, *argv: str) -> Completed:
    """Run a short query command.

    Returns
    -------
    Completed
        The command's outcome.
    """
    return environment.runner(list(argv), QUERY_TIMEOUT_SECONDS)


def unit_property(environment: Environment, unit: str, name: str) -> str:
    """Return one property of a unit, or an empty string when it cannot be read.

    Returns
    -------
    str
        The property's value, or an empty string.
    """
    done = query(
        environment, "systemctl", "show", unit, f"--property={name}", "--value"
    )
    return done.stdout.strip() if done.returncode == 0 else ""


def _is_new_or_final(current: str, before: str, *, failed: bool) -> bool:
    """Say whether an invocation answers the question being asked.

    Returns
    -------
    bool
        After a failure only a different invocation does; otherwise any does.
    """
    return current != before or not failed


def _restarted(before: str, after: str) -> bool:
    """Say whether two readable invocation IDs differ.

    Returns
    -------
    bool
        False when either is unknown.
    """
    return "" not in {before, after} and before != after


def _invocation_after(environment: Environment, before: str, *, failed: bool) -> str:
    """Return journald's invocation once it is active again.

    A flush that kills journald fails before systemd has restarted it, so after
    a failure this waits, up to ten seconds, for a new invocation to be active.
    After a success one read is enough.

    Returns
    -------
    str
        The invocation ID, possibly empty when journald never came back.
    """
    unit = "systemd-journald.service"
    current = ""
    for _ in range(RESTART_POLLS):
        current = unit_property(environment, unit, "InvocationID")
        active = unit_property(environment, unit, "ActiveState") == "active"
        if not (active and current):
            environment.sleep(1.0)
            continue
        if _is_new_or_final(current, before, failed=failed):
            return current
        environment.sleep(1.0)
    return current


def _read_stamp(path: Path) -> float | None:
    """Read the time a stamp file recorded, or None when it is absent.

    Returns
    -------
    float | None
        The recorded time, or None.
    """
    try:
        return float(path.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        return None


def write_stamp(environment: Environment, name: str) -> None:
    """Record the current time in the stamp *name*."""
    state = environment.paths.state_dir
    state.mkdir(parents=True, exist_ok=True)
    (state / name).write_text(f"{environment.now()}\n", encoding="utf-8")


def forget(environment: Environment, *names: str) -> None:
    """Remove stamps, whether or not they exist."""
    for name in names:
        (environment.paths.state_dir / name).unlink(missing_ok=True)


def fail(environment: Environment, text: str) -> int:
    """Log a failure, start the back-off and return the failing exit status.

    Returns
    -------
    int
        Always 1.
    """
    environment.emit(ERROR, f"FAILED: {text}")
    write_stamp(environment, "failed")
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
        runtime_bytes=runtime_bytes(paths.runtime_root),
        free=free,
        keep_free=settings.keep_free,
        file_size=settings.file_size,
        boot_flush=boot_flush,
        failure_age=None if failed_at is None else environment.now() - failed_at,
        waiting_noted=(paths.state_dir / "waiting").exists(),
    )


def shed(environment: Environment, policy: Policy) -> None:
    """Delete the oldest archived runtime files down to the limit, and say how much.

    ``--directory`` keeps ``journalctl`` to the runtime journal: without it the
    vacuum would also trim the persistent journal.
    """
    before = runtime_bytes(environment.paths.runtime_root)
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
    lost = before - runtime_bytes(environment.paths.runtime_root)
    if lost > 0:
        environment.emit(
            NOTICE,
            f"discarded {format_size(lost)} of the oldest archived runtime journal "
            f"files so the flush fits within {format_size(policy.max_runtime)}",
        )


def _flush_problem(
    environment: Environment, done: Completed, invocation: tuple[str, str]
) -> str | None:
    """Describe what went wrong with a flush, or return None when it worked.

    Returns
    -------
    str | None
        The problems joined, or None when the flush worked.
    """
    problems: list[str] = []
    before, after = invocation
    if _restarted(before, after):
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


def flush(environment: Environment, observation: Observation, policy: Policy) -> int:
    """Flush the runtime journal and report what happened.

    Returns
    -------
    int
        0 on success, 1 on failure.
    """
    invocation = unit_property(environment, "systemd-journald.service", "InvocationID")
    started = environment.now()
    done = environment.runner(["journalctl", "--flush"], FLUSH_TIMEOUT_SECONDS)
    elapsed = environment.now() - started
    after = _invocation_after(environment, invocation, failed=done.returncode != 0)
    problem = _flush_problem(environment, done, (invocation, after))
    if problem is not None:
        return fail(
            environment,
            f"{problem} (runtime journal was {format_size(observation.runtime_bytes)})",
        )
    forget(environment, "failed", "waiting")
    free, _ = environment.free_space(environment.paths.persistent_dir)
    environment.emit(
        INFO,
        f"flushed {format_size(observation.runtime_bytes)} of runtime journal to "
        f"{environment.paths.persistent_dir} in {elapsed:.1f}s; journald had been "
        f"logging to memory only; {format_size(free)} free",
    )
    return 0
