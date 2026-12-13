"""Return killed builds' tokens by attribution, without restarting the cache.

Under the accepted default ``starved`` policy, a cached build killed while its
work still waits in the managed server's pre-spawn jobserver wait leaves no
compiler the server can show. Since buildlimits ADR 012 the supervisor
attributes the server's visible compiler roots to the cached groups that can
still own them, and returns every server-drain token that visible work does
not need. Invisible work needs none, so the killed builds' tokens return on
the next poll, with no recovery transaction and no cache restart. That is the
behaviour leynos/buildlimits#84 asked for: before it, this incident held the
pool until the starvation trigger stopped and restarted the whole server.

This fixture:

1. records the cache unit's ``MainPID`` and the recovery attempt count;
2. starts one build per admitted slot, each waiting on its own jobserver FIFO,
   and kills every one while its work waits;
3. requires every token back and the drain fault clear, while no recovery
   phase is ever reported and the attempt count and cache ``MainPID`` stay
   unchanged;
4. starts one more build, which must be admitted at once and succeed.

No operator command runs, and no file the supervisor reads is written. The
orphan that stays visible, and the recovery it still needs, is covered by
``cached_wait.py``.

Usage::

    cached_attributed.py <adapter> <bin-dir> <builds>

It lowers its own soft open-file limit before it starts any build, for the
same reason its sibling does: the supervisor refuses a caller whose soft limit
exceeds its own hard limit, and the scenario pins the supervisor at 65536. The
single JSON document printed at the end is the verification evidence.
"""

from __future__ import annotations

import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - reads the cache unit and drives the adapter.
import sys
import tempfile
import time
from pathlib import Path

from cached_build import detach_waiting, lower_soft_limit, refusal, start, stop
from cached_wait_status import (
    RecoveryError,
    recovery_phase,
    require_idle,
    restored,
    status,
)

# The phases a recovery transaction passes through once it opens. Attribution
# must release the tokens without any of them appearing.
_PHASES = ("quiescing", "stopping", "accounting", "restarting")
# Attribution polls once a second, so the release is due within a few seconds
# of the killed groups' scopes emptying; this bound only ends a failed wait.
_RELEASE_SECONDS = 60.0


def _cache_main_pid() -> str:
    """Read the managed cache unit's main process ID from the user manager.

    Returns
    -------
    str
        The ``MainPID`` the manager reports, which changes if the cache is
        stopped and started again.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv, no shell.
        [
            "systemctl",
            "--user",
            "show",
            "--property=MainPID",
            "--value",
            "buildlimits-sccache.service",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    ).stdout.strip()


def _recovery_attempts(document: dict[str, object]) -> object:
    """Return the recovery attempt count a status document reports.

    Returns
    -------
    object
        The ``cache_recovery.attempts`` value, or ``None`` when it is absent.
    """
    transaction = document.get("cache_recovery")
    return transaction.get("attempts") if isinstance(transaction, dict) else None


def _await_attribution() -> tuple[dict[str, object], set[str]]:
    """Wait for the pool to be restored, collecting any recovery phase seen.

    Returns
    -------
    tuple[dict[str, object], set[str]]
        The restored status document and every recovery phase observed while
        waiting for it.

    Raises
    ------
    RecoveryError
        If the tokens are not all returned in time.
    """
    seen: set[str] = set()
    deadline = time.monotonic() + _RELEASE_SECONDS
    while time.monotonic() < deadline:
        document = status()
        phase = recovery_phase(document)
        if phase in _PHASES:
            seen.add(str(phase))
        if restored(document):
            return document, seen
        time.sleep(0.05)
    msg = f"the killed builds' tokens were not returned by attribution: {status()}"
    raise RecoveryError(msg)


def _later_build(adapter: str, work: Path) -> int:
    """Run one more build, which the restored pool must admit at once.

    Returns
    -------
    int
        The build's exit status.

    Raises
    ------
    RecoveryError
        If the build does not finish, which would mean it was left queued.
    """
    later = start(adapter, work, None)
    try:
        return later.wait(timeout=60)
    except subprocess.TimeoutExpired as error:
        msg = f"the later build was not admitted: {refusal(later)}"
        raise RecoveryError(msg) from error
    finally:
        stop(later)


def _exercise(adapter: str, work: Path, builds: int) -> dict[str, object]:
    """Kill waiting cached builds and observe the attributed release.

    Returns
    -------
    dict[str, object]
        The evidence document.
    """
    before = status()
    pid_before = _cache_main_pid()
    detach_waiting(adapter, work, builds)
    released, phases = _await_attribution()
    pid_after = _cache_main_pid()
    return {
        "killed_builds": builds,
        "phases_seen": sorted(phases),
        "attempts_before": _recovery_attempts(before),
        "attempts_after": _recovery_attempts(released),
        "cache_restarted": pid_before != pid_after,
        "held_after": released["held"],
        "fault_after": released["drain_fault"],
        "caching_after": released["caching"],
        "later_build_code": _later_build(adapter, work),
    }


def main(argv: list[str]) -> int:
    """Drive the whole scenario and print its evidence.

    Returns
    -------
    int
        Zero once every observation held.
    """
    adapter, _bin_dir, builds = argv[0], argv[1], int(argv[2])
    work = Path(tempfile.mkdtemp(prefix="cached-attributed-"))
    lower_soft_limit()
    require_idle(status())
    collected = _exercise(adapter, work, builds)
    print(json.dumps(collected, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
