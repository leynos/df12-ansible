"""Flush the runtime journal and judge what came of it.

Flushing is the one step that can kill journald, so it is kept apart: it runs
the command, waits for journald to be active again if the flush restarted it,
and checks the outcome against four signs of success.
"""

from __future__ import annotations

import dataclasses

from journald_flush_actions import unit_property
from journald_flush_host import (
    FLUSH_TIMEOUT_SECONDS,
    Completed,
    Environment,
    flush_command,
)
from journald_flush_runtime import journal_files

RESTART_POLLS = 10
JOURNALD = "systemd-journald.service"


def _restarted(before: str, after: str) -> bool:
    """Say whether two readable invocation IDs differ.

    Returns
    -------
    bool
        False when either is unknown.
    """
    return "" not in {before, after} and before != after


def _answers(*, active: bool, current: str, before: str, failed: bool) -> bool:
    """Say whether an invocation read answers the question being asked.

    Returns
    -------
    bool
        True when journald is active with an invocation; after a failure that
        invocation must also differ from the one before.
    """
    return bool(active and current) and (current != before or not failed)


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
    current = ""
    for _ in range(RESTART_POLLS):
        current = unit_property(environment, JOURNALD, "InvocationID")
        active = unit_property(environment, JOURNALD, "ActiveState") == "active"
        if _answers(active=active, current=current, before=before, failed=failed):
            return current
        environment.sleep(1.0)
    return current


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
        if not environment.files.exists(environment.paths.flag):
            problems.append("journald did not set its flushed flag")
        if journal_files(environment):
            problems.append("the runtime journal is still in /run")
    return "; ".join(problems) or None


@dataclasses.dataclass(frozen=True, slots=True)
class FlushResult:
    """What a flush came to."""

    elapsed: float
    problem: str | None

    @property
    def worked(self) -> bool:
        """Whether the flush returned journald to disk."""
        return self.problem is None


def flush(environment: Environment) -> FlushResult:
    """Flush the runtime journal and judge the outcome.

    The caller reports the result: this logs nothing and writes no stamp.

    Parameters
    ----------
    environment : Environment
        The host.

    Returns
    -------
    FlushResult
        How long it took, and what went wrong, if anything.
    """
    invocation = unit_property(environment, JOURNALD, "InvocationID")
    started = environment.now()
    done = environment.runner(flush_command(), FLUSH_TIMEOUT_SECONDS)
    elapsed = environment.now() - started
    after = _invocation_after(environment, invocation, failed=done.returncode != 0)
    return FlushResult(elapsed, _flush_problem(environment, done, (invocation, after)))
