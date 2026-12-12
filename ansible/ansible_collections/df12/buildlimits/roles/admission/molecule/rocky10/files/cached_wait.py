"""Recover a provisioned supervisor from cached work that outlived its caller.

This fixture drives the managed cache the way issue #285's incident did, and
is the Molecule counterpart of ``tests.test_cache_recovery_systemd``:

1. start one build per admitted slot, let the managed cache spawn a blocking
   compiler from its jobserver slot, then kill the caller, so one visible
   orphaned compiler remains per retained group;
2. read the supervisor's own gauges, which must still hold each token while
   the live cache cannot account for that work;
3. start one more build, which cannot be admitted because those retained
   groups hold every token admission has, and must therefore wait;
4. run the operator's own ``build-limits-recover --wait`` command;
5. require the transaction to end, the fault to clear, and that build to
   finish on its own the moment a released token is available.

Nothing here infers recovery from elapsed time: the only token the release
returns is one the drain probe released after the service was verified
stopped and empty, and every claim is read back from the supervisor's status
document rather than from a file this fixture wrote.

This is the operator-driven half of a pair: ``cached_starved.py`` runs the
same incident under the ``starved`` policy, where the supervisor opens the
transaction itself. The incident they share — starting waited builds, killing
them, and queueing one more behind the tokens they retain — lives in
``cached_build``; the predicates and transport live in ``cached_wait_status``.
Only the recovery step differs, so only it is written twice. Every module here
is copied into the same fixture directory, so the imports resolve through the
script's own directory.

Usage::

    cached_wait.py <adapter> <bin-dir> <builds>

It lowers its own soft open-file limit before it starts any build, because the
supervisor refuses a caller whose soft limit exceeds its own hard limit and the
scenario pins the supervisor at 65536. The single JSON document printed at the
end is the verification evidence.
"""

from __future__ import annotations

import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - drives the adapter under test.
import sys
import tempfile
from pathlib import Path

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
    evidence,
    require_idle,
    retained,
    settled,
    status,
    wait_for,
)


def _recover(binary: str) -> subprocess.CompletedProcess[str]:
    """Run the operator's own recovery command and wait for its outcome.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The command's result, whose exit status is part of the evidence.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed fixture argv, no shell.
        [binary, "--wait", "--wait-timeout", "240"],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


def _await_recovery(
    bin_dir: str, waiting: subprocess.Popen[bytes]
) -> subprocess.CompletedProcess[str]:
    """Run the operator's command and require the waiting build to finish.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The command's own result, whose exit status is part of the evidence.

    Raises
    ------
    RecoveryError
        If the fault outlives the command, or the queued build does not
        finish successfully once a released token reaches it.
    """
    result = _recover(str(Path(bin_dir) / "build-limits-recover"))
    if not wait_for(lambda: not retained(status()), timeout=60):
        msg = f"recovery left the fault in place: {status()}"
        raise RecoveryError(msg)
    if waiting.wait(timeout=120) != 0:
        msg = f"the queued build failed after recovery: {waiting.returncode}"
        raise RecoveryError(msg)
    return result


def _queue_and_recover(
    adapter: str, bin_dir: str, work: Path, detached: dict[str, object]
) -> dict[str, object]:
    """Queue one requester behind the retained tokens and recover admission.

    Returns
    -------
    dict[str, object]
        The evidence document.
    """
    waiting = start(adapter, work, None)
    try:
        await_queued(waiting)
        result = _await_recovery(bin_dir, waiting)
        return evidence(detached, result, settled())
    finally:
        stop(waiting)


def _exercise(adapter: str, bin_dir: str, work: Path, builds: int) -> dict[str, object]:
    """Detach cached work, queue a requester, and recover admission.

    Returns
    -------
    dict[str, object]
        The evidence document.
    """
    detach(adapter, work, builds)
    detached = await_detached(builds)
    return _queue_and_recover(adapter, bin_dir, work, detached)


def main(argv: list[str]) -> int:
    """Drive the whole scenario and print its evidence.

    Returns
    -------
    int
        Zero once every observation held.
    """
    adapter, bin_dir, builds = argv[0], argv[1], int(argv[2])
    work = Path(tempfile.mkdtemp(prefix="cached-wait-"))
    lower_soft_limit()
    require_idle(status())
    collected = _exercise(adapter, bin_dir, work, builds)
    print(json.dumps(collected, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
