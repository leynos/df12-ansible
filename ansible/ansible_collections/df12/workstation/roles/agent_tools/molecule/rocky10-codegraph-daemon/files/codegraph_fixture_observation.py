"""Verify the resident CodeGraph engine as one consistent identity.

Systemd, procfs and the stand-in's event log change at different moments. A
check that reads them one after another can disagree with itself while nothing
is wrong (a start still becoming visible, a ``/proc`` entry unreadable for a
tick) or because something is wrong (a restart, a second engine). This module
separates the two cases:

1. *Establish* an identity: wait, within a bound, for the fixture's start event
   to name the unit's current ``MainPID`` and for procfs to give that PID a
   start time. Start-up transitions are tolerated here.
2. *Judge* a single snapshot against that identity with a pure function.
   Unsettled readings are retried; a replaced process, a duplicate engine, the
   wrong UID or the wrong cgroup is a failure at once.

PID plus procfs start time is the identity, so a recycled PID is not mistaken
for the engine it replaced. Reading lives in ``codegraph_fixture_queries``;
the clock lives in ``codegraph_fixture_timing``.
"""

from __future__ import annotations

from codegraph_fixture_processes import active_service
from codegraph_fixture_queries import (
    EngineIdentity,
    Probe,
    Readers,
    Snapshot,
    UnitState,
    codegraph_uid,
    system_readers,
    take_snapshot,
)
from codegraph_fixture_support import START_EVENT
from codegraph_fixture_systemd import (
    CLIENT_TIMEOUT_SECONDS,
    POLL_INTERVAL_SECONDS,
    SERVICE,
)
from codegraph_fixture_timing import REAL_TIMING, Timing, poll


def establish_identity(
    readers: Readers, timing: Timing
) -> tuple[UnitState, EngineIdentity]:
    """Wait for the current engine's listener, then pin its identity.

    Parameters
    ----------
    readers
        Where readings come from.
    timing
        Clock and sleep bounding the wait.

    Returns
    -------
    tuple[UnitState, EngineIdentity]
        The unit state read with the identity, and the identity itself.

    Raises
    ------
    RuntimeError
        If no active MainPID logged a start event within the bounded interval.
    """
    last_state: list[UnitState] = []

    def attempt(_deadline: float) -> tuple[UnitState, EngineIdentity] | None:
        """Return an identity once listener, MainPID and procfs agree.

        Returns
        -------
        tuple[UnitState, EngineIdentity] or None
            The identity, or ``None`` to try again.
        """
        state = readers.unit()
        last_state[:] = [state]
        if state.main_pid is None or not readers.has_start_event(state.main_pid):
            return None
        ticks = readers.start_ticks(state.main_pid)
        if isinstance(ticks, Probe):
            return None
        return state, EngineIdentity(state.main_pid, ticks)

    found = poll(
        attempt, timing, timeout=CLIENT_TIMEOUT_SECONDS, interval=POLL_INTERVAL_SECONDS
    )
    if found is None:
        message = (
            f"timed out waiting for a listening {SERVICE} MainPID with a "
            f"{START_EVENT!r} event and a procfs start time: {last_state!r}"
        )
        raise RuntimeError(message)
    return found


def _identity_holds(
    identity: EngineIdentity, ticks: int | Probe, main_pid: int | None
) -> bool:
    """Check one identity reading pair.

    Returns
    -------
    bool
        True when the identity holds; False when procfs was unreadable.

    Raises
    ------
    RuntimeError
        If the PID is gone, was reused, or is no longer systemd's MainPID.
    """
    if ticks is Probe.UNREADABLE:
        return False
    if ticks != identity.start_ticks:
        message = (
            f"engine PID {identity.pid} (start {identity.start_ticks}) was "
            f"replaced or exited: procfs now reports start {ticks!r}"
        )
        raise RuntimeError(message)
    if main_pid != identity.pid:
        message = (
            f"{SERVICE} MainPID changed from {identity.pid} to {main_pid!r} "
            "while the engine was being verified"
        )
        raise RuntimeError(message)
    return True


def judge(
    identity: EngineIdentity,
    snapshot: Snapshot,
    *,
    control_group: str,
    expected_uid: str,
) -> bool:
    """Judge one snapshot against the pinned identity.

    Parameters
    ----------
    identity
        The engine established before the snapshot was taken.
    snapshot
        Readings from one pass over systemd and procfs.
    control_group
        The unit's ControlGroup, which the engine must sit in.
    expected_uid
        The UID every engine UID must equal.

    Returns
    -------
    bool
        True when the snapshot settles the verdict as healthy; False when a
        reading was unreadable or unclassifiable and should be retried.

    Raises
    ------
    RuntimeError
        On a replacement, duplicate engine, wrong cgroup or wrong UID.
    """
    pid = identity.pid
    # A second engine is definite whatever else was unreadable, so it is judged
    # first: retrying could let it exit before the next look.
    if snapshot.engines - {pid}:
        message = (
            f"expected only MainPID {pid} to run the stand-in engine; "
            f"found {sorted(snapshot.engines)}"
        )
        raise RuntimeError(message)
    if not _identity_holds(identity, snapshot.ticks_before, snapshot.main_pid_before):
        return False
    if pid not in snapshot.engines:
        # The identity still matches, so the process exists and merely was not
        # classifiable (cmdline unreadable mid-exec): look again.
        return False
    if not isinstance(snapshot.cgroup, str) or not isinstance(snapshot.uids, frozenset):
        return False
    _require_placement(
        pid, (snapshot.cgroup, snapshot.uids), control_group, expected_uid
    )
    return _identity_holds(identity, snapshot.ticks_after, snapshot.main_pid_after)


def _require_placement(
    pid: int,
    placement: tuple[str, frozenset[str]],
    control_group: str,
    expected_uid: str,
) -> None:
    """Require the engine's cgroup and UIDs to be the managed ones.

    Raises
    ------
    RuntimeError
        If the unit has no cgroup, the process sits elsewhere, or any UID
        differs (which would charge inotify watches to another account).
    """
    cgroup, uids = placement
    if not control_group.startswith("/") or cgroup != control_group:
        message = (
            f"engine PID {pid} is outside {SERVICE} ControlGroup="
            f"{control_group!r}: {cgroup!r}"
        )
        raise RuntimeError(message)
    if uids != {expected_uid}:
        message = (
            f"engine PID {pid} does not run as codegraph (uid {expected_uid}): "
            f"{sorted(uids)}"
        )
        raise RuntimeError(message)


def verify_engine_owner(
    expected_uid: str,
    *,
    readers: Readers | None = None,
    timing: Timing | None = None,
) -> int:
    """Require exactly one engine, owned by the unit's cgroup and UID.

    Parameters
    ----------
    expected_uid
        UID the engine must run as, resolved by the caller.
    readers
        Readings to use; the live system when omitted.
    timing
        Clock and sleep; real time when omitted.

    Returns
    -------
    int
        The verified systemd ``MainPID``.

    Raises
    ------
    RuntimeError
        If the engine is replaced, duplicated, or in the wrong cgroup or UID,
        or if a reading never settles within the bounded interval.
    """
    readers = readers or system_readers()
    timing = timing or REAL_TIMING
    state, identity = establish_identity(readers, timing)

    def attempt(_deadline: float) -> bool | None:
        """Take and judge one snapshot.

        Returns
        -------
        bool or None
            True once settled healthy; ``None`` asks for another snapshot.
        """
        snapshot = take_snapshot(readers, identity)
        settled = judge(
            identity,
            snapshot,
            control_group=state.control_group,
            expected_uid=expected_uid,
        )
        return True if settled else None

    if (
        poll(
            attempt,
            timing,
            timeout=CLIENT_TIMEOUT_SECONDS,
            interval=POLL_INTERVAL_SECONDS,
        )
        is None
    ):
        message = (
            f"procfs for engine PID {identity.pid} stayed unreadable or unclassifiable"
        )
        raise RuntimeError(message)
    return identity.pid


def verify_active_engine() -> int:
    """Require an active unit, then verify its engine's identity and owner.

    Returns
    -------
    int
        The verified managed engine PID.
    """
    active_service()
    return verify_engine_owner(codegraph_uid())
