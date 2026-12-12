"""Hold running and queued cached builds across the role's package upgrade.

The verifier starts this driver before it includes the admission role with a
new package pin. The first build waits inside the managed cache for a jobserver
token, holding the only admission slot; the second remains queued. The driver
releases the first only after systemd reports that the role's restart handler
has begun stopping the supervisor, then waits for both builds to finish.

Usage::

    graceful_upgrade.py <adapter> <work-directory>

The ready file and final JSON document distinguish a real live upgrade from a
restart that happened after both builds had already finished.
"""

from __future__ import annotations

import json
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] - observes the production systemd state.
import sys
from pathlib import Path

from cached_build import await_queued, lower_soft_limit, refusal, start, stop
from cached_wait_status import RecoveryError, status, wait_for


def _supervisor_is_stopping() -> bool:
    """Return whether systemd has begun the production restart handler.

    Returns
    -------
    bool
        Whether the supervisor is deactivating.

    Raises
    ------
    RecoveryError
        If systemd cannot report the supervisor state.
    """
    try:
        result = subprocess.run(
            [
                "/usr/bin/systemctl",
                "--user",
                "show",
                "--property=ActiveState",
                "--value",
                "buildlimits-supervisor.service",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        msg = f"cannot read the supervisor's systemd state: {error}"
        raise RecoveryError(msg) from error
    if result.returncode != 0:
        msg = (
            "cannot read the supervisor's systemd state "
            f"(rc={result.returncode}): {result.stderr.strip()}"
        )
        raise RecoveryError(msg)
    state = result.stdout.strip()
    if not state:
        msg = "cannot read the supervisor's systemd state: empty ActiveState"
        raise RecoveryError(msg)
    return state == "deactivating"


def _require_waited_build(first: subprocess.Popen[bytes], marker: Path) -> None:
    """Require the first request to reach the cache before the upgrade.

    Raises
    ------
    RecoveryError
        If the running build does not reach the cache.
    """
    if not wait_for(marker.exists, timeout=60):
        msg = f"the running build never reached the cache: {refusal(first)}"
        raise RecoveryError(msg)


def _require_single_held_slot(first: subprocess.Popen[bytes]) -> None:
    """Require the historical supervisor to hold its only token.

    Raises
    ------
    RecoveryError
        If the supervisor has another slot or the first build is not held.
    """
    document = status()
    if document["capacity"] != 1:
        msg = f"upgrade fixture needs one admission slot: {document}"
        raise RecoveryError(msg)
    if not wait_for(lambda: status()["held"] == 1, timeout=60):
        msg = f"first build never held the admission slot: {status()}"
        raise RecoveryError(msg)
    if first.poll() is not None:
        msg = f"first build ended before upgrade: {refusal(first)}"
        raise RecoveryError(msg)


def _require_work_before_restart(work: Path) -> dict[str, object]:
    """Record one held slot and a queued request before the role runs.

    Returns
    -------
    dict[str, object]
        Evidence that both builds were in progress before the upgrade.

    Raises
    ------
    RecoveryError
        If there is no running build or queued request.
    """
    document = status()
    queued = document["queued"]
    if not isinstance(queued, list):
        queued = []
    if document["held"] != 1 or not queued:
        msg = f"upgrade did not begin with running and queued work: {document}"
        raise RecoveryError(msg)
    evidence: dict[str, object] = {
        "held_before": document["held"],
        "queued_before": len(queued),
    }
    # The verify playbook watches ready.json; publish only the complete record.
    pending = work / "ready.json.tmp"
    pending.write_text(json.dumps(evidence), encoding="utf-8")
    pending.replace(work / "ready.json")
    return evidence


def _exercise(adapter: str, work: Path) -> dict[str, object]:
    """Run two builds through the role's graceful restart.

    Returns
    -------
    dict[str, object]
        Evidence of successful running and queued builds after restart.

    Raises
    ------
    RecoveryError
        If the restart or either build does not complete correctly.
    """
    jobserver = work / "jobserver"
    os.mkfifo(jobserver, 0o600)
    jobserver_fd = os.open(jobserver, os.O_RDWR)
    first = start(adapter, work, str(jobserver))
    second: subprocess.Popen[bytes] | None = None
    try:
        _require_waited_build(first, Path(f"{jobserver}.waiting"))
        _require_single_held_slot(first)
        second = start(adapter, work, None)
        await_queued(second)
        evidence = _require_work_before_restart(work)
        if not wait_for(_supervisor_is_stopping, timeout=600):
            msg = "the admission role did not restart while a build held the slot"
            raise RecoveryError(msg)
        evidence["stopping_with_work"] = True
        os.write(jobserver_fd, b"+")
        first_rc = first.wait(timeout=120)
        second_rc = second.wait(timeout=120)
        if first_rc != 0 or second_rc != 0:
            msg = (
                f"builds failed across restart: running={first_rc}, queued={second_rc}"
            )
            raise RecoveryError(msg)
        evidence["running_rc"] = first_rc
        evidence["queued_rc"] = second_rc
        return evidence
    finally:
        stop(first)
        if second is not None:
            stop(second)
        os.close(jobserver_fd)


def main(argv: list[str]) -> int:
    """Emit one JSON evidence record after both builds survive the upgrade.

    Parameters
    ----------
    argv : list[str]
        Adapter path and a disposable work directory.

    Returns
    -------
    int
        Zero when the running and queued builds both succeeded.
    """
    adapter, work = argv
    lower_soft_limit()
    result = _exercise(adapter, Path(work))
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
