"""Recover a starved pool without an operator, as the ``starved`` policy does.

``cached_wait.py`` proves the operator's command recovers retained cache work.
This fixture proves the *other* half of the accepted default: no operator runs
anything here, and the supervisor's own starvation trigger must open the
transaction, stop the cache under the barrier, wait for the drain probe to
account for it, and restart it.

The incident is the shared one in ``cached_build``: one build per admitted
slot, each killed after its blocking compiler spawned so one visible root
remains per retained group, then one more build that cannot be admitted
because those groups hold every token. What differs is only step 4 — the
recovery is observed rather than commanded, so this fixture never invokes
``build-limits-recover`` and never writes a file the supervisor reads.

The visible roots are held past the package's 600-second visible-root grace.
That is deliberate: if they cleared earlier, attribution could return every
retained token and retire the transaction without stopping the cache, and the
exercise would prove the attribution path while claiming the stop path. The
stop is therefore the deadline stop, and the fixture requires independent
evidence of it — the restart barrier and a changed cache main process — rather
than accepting any transaction phase.

Two claims hold of the automatic trigger and are worth stating, because they
are what make it safe to run unattended. It acts only on a retained drain that
has held the live-work classification without a break for the package's
300-second age while requests wait, and it re-reads the classification and the
whole admission snapshot immediately before the stop. A predicate that merely
saw starvation once, at some earlier step, would not be enough.

The evidence this prints is deliberately separate from the operator-driven
one: both fixtures print through ``cached_wait_status``'s transport, but only
the phases a supervisor chose for itself can be asserted on here.

Usage::

    cached_starved.py <adapter> <bin-dir> <builds>

It lowers its own soft open-file limit before it starts any build, for the
same reason its sibling does: the supervisor refuses a caller whose soft limit
exceeds its own hard limit, and the scenario pins the supervisor at 65536. The
single JSON document printed at the end is the verification evidence.
"""

from __future__ import annotations

import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - drives the adapter under test.
import sys
import tempfile
import time
import typing as typ
from pathlib import Path

from buildlimits.config import runtime_dir
from cached_build import (
    await_detached,
    await_queued,
    detach,
    lower_soft_limit,
    start,
    stop,
)
from cached_wait_status import (
    RecoveryError,
    recovery_phase,
    require_idle,
    restored,
    roots_visible,
    status,
    wait_for,
)

# The phases a transaction passes through once it has opened. Observing any of
# them proves the supervisor did the work itself: no command was run here. The
# idle phase is deliberately absent, because a transaction that never opened
# also reports idle, which is the failure this set is meant to catch.
_PHASES = ("quiescing", "stopping", "accounting", "restarting")

# The managed cache's main process, whose identity proves a stop and restart.
_CACHE_UNIT = "buildlimits-sccache.service"

# The visible roots must outlast the package's 300-second retained-drain
# trigger and its 600-second visible-root grace, or attribution retires the
# transaction before the deadline stop that this exercise exists to prove.
# The stop retries back off to two minutes, so the deadline attempt can land
# just over sixteen minutes after the work was retained; the margin covers a
# slow tick without letting the root clear first.
_BLOCK_SECONDS = 1800.0

# The observation window covers the trigger, the whole grace and the capped
# retry backoff. The run is judged by what it left behind: a transaction that
# opens and closes faster than the poll interval could go unnoticed in flight,
# but here the stop is held by a visible root for ten minutes, so every phase
# is observable.
_OBSERVATION_SECONDS = 1400.0

# The recovery queues the cache start with ``--no-block`` and releases the
# cache hold before systemd publishes the new main process, so the restart
# evidence has to poll for it rather than read once.
_CACHE_START_TIMEOUT_SECONDS = 60.0


class _Observation(typ.NamedTuple):
    """What one watch of the automatic transaction established."""

    phases: set[str]
    barrier_seen: bool


def _watch_phases() -> _Observation:
    """Collect the transaction phases and restart barrier while recovery runs.

    Returns
    -------
    _Observation
        Every phase seen at least once, and whether the restart barrier was
        ever observed. The barrier is written before the stop is requested and
        cleared only after the restart, so it ties the transaction to the
        stop path rather than an attribution-only retirement.

    Raises
    ------
    RecoveryError
        If the supervisor cannot be asked, which would make the phases it
        chose unobservable rather than absent.
    """  # ruff: ignore[docstring-extraneous-exception] - status() raises it.
    seen: set[str] = set()
    barrier = runtime_dir() / "cache-recovery"
    barrier_seen = False
    deadline = time.monotonic() + _OBSERVATION_SECONDS
    while time.monotonic() < deadline:
        document = status()
        phase = recovery_phase(document)
        if phase in _PHASES:
            seen.add(str(phase))
        barrier_seen = barrier_seen or barrier.exists()
        # A retired fault ends the transaction's work whatever phase the
        # supervisor was last seen in: the drain probe clears it only after
        # the service was verified stopped and empty. Reading both from one
        # document keeps the phase and the fault describing the same instant.
        if document["drain_fault_kind"] != "live_work":
            return _Observation(seen, barrier_seen)
        time.sleep(0.05)
    return _Observation(seen, barrier_seen)


def _cache_main_pid() -> int:
    """Read the managed cache's main process id from the owner's manager.

    Returns
    -------
    int
        The service's main process id, or zero when it is not running.

    Raises
    ------
    RecoveryError
        If the manager cannot be asked or does not answer with a process id.
    """
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv, no shell.
        [
            "/usr/bin/systemctl",
            "--user",
            "show",
            _CACHE_UNIT,
            "--property=MainPID",
            "--value",
        ],
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    if completed.returncode != 0:
        msg = f"cannot read {_CACHE_UNIT}'s main process: {completed.stderr.strip()}"
        raise RecoveryError(msg)
    try:
        return int(completed.stdout.strip())
    except ValueError as error:
        msg = f"{_CACHE_UNIT} reported no main process id: {completed.stdout!r}"
        raise RecoveryError(msg) from error


def _cache_restarted(before: int, after: int) -> bool:
    """Report whether two readings describe different running cache processes.

    Returns
    -------
    bool
        Whether both readings name a process and the process changed.
    """
    if before <= 0:
        return False
    return after > 0 and after != before


def _different_process(observed: int, different_from: int | None) -> bool:
    """Report whether an observed process is running and not the old one.

    Returns
    -------
    bool
        Whether the observation qualifies as a new running process.
    """
    if observed <= 0:
        return False
    return different_from is None or observed != different_from


def _await_cache_pid(*, different_from: int | None = None) -> int:
    """Wait for the managed cache to report a running main process.

    Parameters
    ----------
    different_from : int or None
        When given, the observed process id must differ from this one.

    Returns
    -------
    int
        The observed main process id.

    Raises
    ------
    RecoveryError
        If no qualifying process appears within the bounded wait.
    """
    deadline = time.monotonic() + _CACHE_START_TIMEOUT_SECONDS
    observed = 0
    while time.monotonic() < deadline:
        observed = _cache_main_pid()
        if _different_process(observed, different_from):
            return observed
        time.sleep(0.1)
    msg = (
        f"{_CACHE_UNIT} did not start a new main process "
        f"(before={different_from}, last={observed})"
    )
    raise RecoveryError(msg)


def _require_pool_restored() -> None:
    """Require the supervisor to report a fully restored pool.

    Raises
    ------
    RecoveryError
        If the retained-work fault never clears or the cache never returns.
    """
    if not wait_for(lambda: restored(status()), timeout=60):
        msg = f"the starved supervisor never recovered its pool: {status()}"
        raise RecoveryError(msg)


def _require_stop_evidence(observation: _Observation, main_pid: int) -> int:
    """Require the stop's barrier and a changed cache process.

    Returns
    -------
    int
        The managed cache's main process id after the recovery.

    Raises
    ------
    RecoveryError
        If the transaction retired without the stop's barrier, the cache
        process did not change, or no transaction phase was observed.
    """
    if not observation.barrier_seen:
        msg = (
            "the starvation trigger retired the retained work without the "
            f"automatic stop's restart barrier: {status()}"
        )
        raise RecoveryError(msg)
    after = _await_cache_pid(different_from=main_pid)
    if not observation.phases:
        msg = (
            "the starvation trigger recovered the pool without the supervisor "
            f"reporting any transaction phase: {status()}"
        )
        raise RecoveryError(msg)
    return after


def _require_admitted(waiting: subprocess.Popen[bytes]) -> None:
    """Require the queued build to finish and the pool to settle behind it.

    Raises
    ------
    RecoveryError
        If the build fails after the release or the pool does not settle.
    """
    if waiting.wait(timeout=120) != 0:
        msg = (
            "the queued build failed after the automatic recovery: "
            f"{waiting.returncode}"
        )
        raise RecoveryError(msg)
    # The build's token returns on a supervisor tick after its process exits,
    # so the evidence must wait for the pool it left behind rather than read
    # the instant the adapter returned.
    if not wait_for(lambda: restored(status()), timeout=60):
        msg = f"the pool did not settle after the queued build: {status()}"
        raise RecoveryError(msg)


def _await_release(
    waiting: subprocess.Popen[bytes], observation: _Observation, main_pid: int
) -> int:
    """Require the starved pool to stop the cache, recover it, and admit the build.

    Returns
    -------
    int
        The managed cache's main process id after the recovery.

    Raises
    ------
    RecoveryError
        If any part of the stop, restart or release evidence is missing.
    """  # ruff: ignore[docstring-extraneous-exception] - the helpers raise it.
    _require_pool_restored()
    after = _require_stop_evidence(observation, main_pid)
    _require_admitted(waiting)
    return after


def _evidence(
    detached: dict[str, object],
    observation: _Observation,
    main_pids: tuple[int, int],
    released: dict[str, object],
) -> dict[str, object]:
    """Collect the observations the verify playbook asserts on.

    Returns
    -------
    dict[str, object]
        The evidence document for the automatic recovery.
    """
    before, after = main_pids
    return {
        "detached_held": detached["held"],
        "detached_kind": detached["drain_fault_kind"],
        "roots_visible": roots_visible(detached),
        "detached_fault": detached["drain_fault"],
        "phases_seen": sorted(observation.phases),
        "barrier_seen": observation.barrier_seen,
        "cache_restarted": _cache_restarted(before, after),
        "held_after": released["held"],
        "fault_after": released["drain_fault"],
        "caching_after": released["caching"],
    }


def _exercise(adapter: str, work: Path, builds: int) -> dict[str, object]:
    """Detach cached work, queue a requester, and let the supervisor recover.

    Returns
    -------
    dict[str, object]
        The evidence document.
    """
    before = _await_cache_pid()
    detach(adapter, work, builds, block_seconds=_BLOCK_SECONDS)
    detached = await_detached(builds)
    waiting = start(adapter, work, None)
    try:
        await_queued(waiting)
        observation = _watch_phases()
        after = _await_release(waiting, observation, before)
        return _evidence(detached, observation, (before, after), status())
    finally:
        stop(waiting)


def main(argv: list[str]) -> int:
    """Drive the whole scenario and print its evidence.

    Returns
    -------
    int
        Zero once every observation held.
    """
    adapter, _bin_dir, builds = argv[0], argv[1], int(argv[2])
    work = Path(tempfile.mkdtemp(prefix="cached-starved-"))
    lower_soft_limit()
    require_idle(status())
    collected = _exercise(adapter, work, builds)
    print(json.dumps(collected, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
