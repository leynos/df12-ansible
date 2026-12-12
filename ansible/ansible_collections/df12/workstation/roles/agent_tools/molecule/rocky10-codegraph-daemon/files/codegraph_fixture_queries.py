"""Read-only observations of the resident CodeGraph engine.

Everything here only reads: systemd properties, the fixture's event log and
procfs. Each reader is a field of :class:`Readers`, so the policy in
``codegraph_fixture_observation`` never touches the system directly and a test
substitutes the whole seam rather than patching module internals.

An unreadable or vanished procfs entry is a *value* (:class:`Probe`), not an
exception: whether it matters is the policy's decision, not the reader's.
"""

from __future__ import annotations

import dataclasses
import enum
import pwd
import typing as typ

from codegraph_fixture_processes import cgroup_for, engine_processes
from codegraph_fixture_procfs import engine_uids, process_start_ticks
from codegraph_fixture_support import START_EVENT, read_events
from codegraph_fixture_systemd import SERVICE, unit_properties

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PROCFS_READ_ERRORS = (OSError, ValueError, IndexError)


class Probe(enum.Enum):
    """Why a procfs reading has no value."""

    GONE = "gone"
    UNREADABLE = "unreadable"


@dataclasses.dataclass(frozen=True, slots=True)
class EngineIdentity:
    """A process that survives only while PID and start time both match."""

    pid: int
    start_ticks: int


@dataclasses.dataclass(frozen=True, slots=True)
class UnitState:
    """The engine unit as systemd reports it now."""

    main_pid: int | None
    control_group: str


@dataclasses.dataclass(frozen=True, slots=True)
class Readers:
    """Every reading the engine verifier may take; none of them writes."""

    unit: cabc.Callable[[], UnitState]
    has_start_event: cabc.Callable[[int], bool]
    start_ticks: cabc.Callable[[int], int | Probe]
    engine_pids: cabc.Callable[[], set[int]]
    cgroup: cabc.Callable[[int], str | Probe]
    uids: cabc.Callable[[int], frozenset[str] | Probe]


@dataclasses.dataclass(frozen=True, slots=True)
class Snapshot:
    """One consistent look at the engine, bracketed by identity readings."""

    ticks_before: int | Probe
    main_pid_before: int | None
    engines: frozenset[int]
    cgroup: str | Probe
    uids: frozenset[str] | Probe
    ticks_after: int | Probe
    main_pid_after: int | None


def _unit_state() -> UnitState:
    """Read the unit now; MainPID is set only while it is active and nonzero.

    Returns
    -------
    UnitState
        The active MainPID (or ``None``) and the unit's ControlGroup.
    """
    properties = unit_properties(SERVICE)
    main_pid = properties.get("MainPID", "")
    is_running = properties.get("ActiveState") == "active"
    pid = int(main_pid) if is_running and main_pid.isdigit() else 0
    return UnitState(pid or None, properties.get("ControlGroup", ""))


def _has_start_event(pid: int) -> bool:
    """Report whether the fixture logged a listener start for this PID.

    Returns
    -------
    bool
        True once a start event names the PID.
    """
    return any(
        event.get("event") == START_EVENT and event.get("pid") == pid
        for event in read_events()
    )


def _probed[T](
    read: cabc.Callable[[int], T | None], errors: tuple[type[Exception], ...]
) -> cabc.Callable[[int], T | Probe]:
    """Wrap a per-PID procfs read so absence and failure become values.

    One wrapper serves every procfs reader, so they cannot drift apart in how
    they treat a vanished (``None``) or unreadable (*errors*) entry.

    Returns
    -------
    collections.abc.Callable
        A reader returning the value, ``Probe.GONE`` for ``None``, or
        ``Probe.UNREADABLE`` when it raised one of *errors*.
    """

    def probe(pid: int) -> T | Probe:
        """Read once for *pid*.

        Returns
        -------
        object
            The value, or why there is none.
        """
        try:
            value = read(pid)
        except errors:
            return Probe.UNREADABLE
        return Probe.GONE if value is None else value

    return probe


def system_readers() -> Readers:
    """Build the readers over the live system.

    Returns
    -------
    Readers
        Readers over systemd, the event log and procfs.
    """
    return Readers(
        unit=_unit_state,
        has_start_event=_has_start_event,
        start_ticks=_probed(process_start_ticks, PROCFS_READ_ERRORS),
        engine_pids=engine_processes,
        cgroup=_probed(cgroup_for, (OSError,)),
        uids=_probed(engine_uids, PROCFS_READ_ERRORS),
    )


def codegraph_uid() -> str:
    """Resolve the dedicated engine account's UID, as a string.

    Returns
    -------
    str
        The ``codegraph`` user's UID.
    """
    return str(pwd.getpwnam("codegraph").pw_uid)


def _identity_reading(
    readers: Readers, identity: EngineIdentity
) -> tuple[int | Probe, int | None]:
    """Read the two things that bracket a snapshot: start time and MainPID.

    Returns
    -------
    tuple[int or Probe, int or None]
        The PID's start ticks and systemd's current MainPID.
    """
    return readers.start_ticks(identity.pid), readers.unit().main_pid


def take_snapshot(readers: Readers, identity: EngineIdentity) -> Snapshot:
    """Read the engine once, with identity readings before and after the scan.

    Returns
    -------
    Snapshot
        The readings, in the order they were taken.
    """
    ticks_before, main_pid_before = _identity_reading(readers, identity)
    engines = frozenset(readers.engine_pids())
    cgroup = readers.cgroup(identity.pid)
    uids = readers.uids(identity.pid)
    ticks_after, main_pid_after = _identity_reading(readers, identity)
    return Snapshot(
        ticks_before=ticks_before,
        main_pid_before=main_pid_before,
        engines=engines,
        cgroup=cgroup,
        uids=uids,
        ticks_after=ticks_after,
        main_pid_after=main_pid_after,
    )
