"""Everything the cached-work fixtures learn from the supervisor's status.

``cached_wait.py`` and ``cached_starved.py`` drive the same incident; this
module reads it back. The transport is ``status``, each predicate answers one
question about a single document, ``settled`` waits for a document that
answers all of them, and ``evidence`` collects what the verify playbook
asserts on for the operator-driven exercise.

Reading one document per answer matters: ``restored`` checks three fields of
the same document, so a settled supervisor is one instant rather than a
sequence of partial reads that could never have agreed.

``RecoveryError`` lives here because the predicates are what decide whether
the scenario reached the state its evidence depends on. The driving side
imports it, so a refusal raised on either side reads as the same fault.
"""

from __future__ import annotations

import re
import time
import typing as typ

from buildlimits.status_client import StatusQueryError, query

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import subprocess

# The drain fault text carries the supervisor's own observation of compiler
# roots, so the visible-work claim can be read from the supervisor rather than
# recomputed here.
_ROOTS_PATTERN = re.compile(r"(\d+) visible compiler root")


class RecoveryError(Exception):
    """The scenario could not reach the state its evidence depends on."""


def wait_for(condition: cabc.Callable[[], bool], timeout: float = 30.0) -> bool:
    """Poll a condition until it holds or the timeout expires.

    Returns
    -------
    bool
        Whether the condition held in time.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return condition()


def status() -> dict[str, object]:
    """Read the supervisor's status document.

    Returns
    -------
    dict[str, object]
        The document.

    Raises
    ------
    RecoveryError
        If the supervisor cannot be asked, which would make every later
        observation meaningless.
    """
    try:
        return query()
    except StatusQueryError as error:
        msg = f"cannot read the supervisor's status: {error}"
        raise RecoveryError(msg) from error


def draining(document: dict[str, object]) -> list[str]:
    """Name the groups whose tokens wait on the managed cache's accounting.

    Returns
    -------
    list[str]
        One name per server-drain group, in the order the document reports
        them. A group in any other state is not holding a token for work the
        cache has yet to account for, so it does not belong here.
    """
    groups = document["groups"]
    if not isinstance(groups, list):
        return []
    return [
        str(group["group"])
        for group in groups
        if isinstance(group, dict) and group["state"] == "server-drain"
    ]


def roots_visible(document: dict[str, object]) -> bool:
    """Report whether the supervisor names at least one visible compiler root.

    Returns
    -------
    bool
        Whether its own observation of compiler roots reads a positive count.
    """
    match = _ROOTS_PATTERN.search(str(document["drain_fault"]))
    return match is not None and int(match.group(1)) > 0


def retained(document: dict[str, object]) -> bool:
    """Report whether the supervisor still retains work it cannot account for.

    Returns
    -------
    bool
        Whether the drain fault still names live cache work.
    """
    return document["drain_fault_kind"] == "live_work"


def require_idle(document: dict[str, object]) -> None:
    """Require no transaction before the fixture detaches any work.

    Both exercises read this the same way, from opposite directions: the
    operator-driven one pins the ``manual`` policy, where a transaction can
    only mean the scenario did not get the configuration its evidence depends
    on, and the starvation one pins ``starved``, where a transaction here
    would mean the supervisor tried to recover a pool that was not yet
    starved. Either way the exercise would be measuring the wrong run.

    Raises
    ------
    RecoveryError
        If a transaction is already in flight.
    """
    transaction = document["cache_recovery"]
    phase = transaction.get("phase") if isinstance(transaction, dict) else None
    if phase != "idle":
        msg = f"a recovery transaction is already in flight: {transaction}"
        raise RecoveryError(msg)


def recovery_phase(document: dict[str, object]) -> str | None:
    """Name the recovery transaction's current phase.

    Returns
    -------
    str or None
        The phase, or None when the document carries no transaction. A
        document without one answers None rather than a stand-in: "the
        supervisor reported no transaction" is exactly what an operator's
        command must be able to observe, and it is not the same observation
        as a transaction sitting in some phase.
    """
    transaction = document["cache_recovery"]
    return transaction.get("phase") if isinstance(transaction, dict) else None


def restored(document: dict[str, object]) -> bool:
    """Report whether the supervisor is fully back to its pre-incident shape.

    Returns
    -------
    bool
        Whether every token is back, the drain fault is gone and the cache is
        composed again. All three are read from one document, so the answer
        describes one instant rather than a sequence of partial reads.
    """
    return (
        document["held"] == 0
        and document["drain_fault"] is None
        and bool(document["caching"])
    )


def settled() -> dict[str, object]:
    """Wait for the pool, the fault and the cache to settle after recovery.

    Every field here follows a supervisor tick rather than the operator's
    command: the released token returns when the group is next observed
    emptied, the fault clears on the next successful drain check, and caching
    resumes when the restarted server is next probed. Reading the document the
    instant the command returns would race all three and report a retained
    token that is not retained.

    Returns
    -------
    dict[str, object]
        The status document showing the restored pool.

    Raises
    ------
    RecoveryError
        If the supervisor never settles, which would mean recovery left
        admission worse off rather than returning the work it freed.
    """
    if not wait_for(lambda: restored(status()), timeout=60):
        msg = f"the supervisor did not settle after recovery: {status()}"
        raise RecoveryError(msg)
    return status()


def evidence(
    detached: dict[str, object],
    result: subprocess.CompletedProcess[str],
    settled_document: dict[str, object],
) -> dict[str, object]:
    """Collect the observations the verify playbook asserts on.

    Returns
    -------
    dict[str, object]
        The evidence document.
    """
    return {
        "detached_held": detached["held"],
        "detached_kind": detached["drain_fault_kind"],
        "retained_groups": len(draining(detached)),
        "roots_visible": roots_visible(detached),
        "detached_fault": detached["drain_fault"],
        "queued_seen": True,
        "recover_code": result.returncode,
        "held_after": settled_document["held"],
        "fault_after": settled_document["drain_fault"],
        "caching_after": settled_document["caching"],
    }
