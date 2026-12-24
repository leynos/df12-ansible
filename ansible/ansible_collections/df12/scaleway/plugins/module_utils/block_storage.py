# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Decide what a block storage volume needs, and wait for it.

:func:`provide_volume` holds the whole policy. It knows neither Ansible nor
HTTP: it reaches the volumes through the :class:`VolumeStore` it is given, and
the time through a :class:`WaitPolicy`.
"""

from __future__ import annotations

import dataclasses as dc
import time
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

POLL_SECONDS = 2.0
AVAILABLE = "available"
IN_USE = "in_use"
ATTACHED = "attached"
ERROR = "error"


class BlockStorageError(Exception):
    """The volume cannot be brought to the requested state."""


@dc.dataclass(frozen=True, slots=True)
class VolumeRequest:
    """The volume a caller wants, and the instance that should hold it."""

    name: str
    size_gb: int
    perf_iops: int
    tags: tuple[str, ...]
    server_id: str


@dc.dataclass(frozen=True, slots=True)
class Volume:
    """A volume that exists.

    ``size_gb`` is fractional because a volume made elsewhere may hold any
    number of bytes. ``owners`` maps each resource that uses the volume to the
    status of that attachment, which can lag behind the volume's own status.
    """

    identifier: str
    name: str
    size_gb: float
    status: str
    owners: cabc.Mapping[str, str]


class VolumeStore(typ.Protocol):
    """The volumes of one project in one zone, held by a remote service.

    Every operation is a remote call and may raise :class:`BlockStorageError`.
    """

    def fetch_named(self, name: str) -> list[Volume]:
        """Return every volume with exactly this name."""

    def fetch(self, identifier: str) -> Volume:
        """Return one volume's current state."""

    def create(self, request: VolumeRequest) -> Volume:
        """Start the creation of an empty volume."""

    def attach(self, identifier: str, server_id: str) -> None:
        """Start to attach a volume to an instance."""


@dc.dataclass(frozen=True, slots=True)
class WaitPolicy:
    """The longest wait for each transition, and the clock that measures it."""

    timeout: float
    now: cabc.Callable[[], float] = time.monotonic
    sleep: cabc.Callable[[float], None] = time.sleep


@dc.dataclass(frozen=True, slots=True)
class Goal:
    """The state to wait for, as :func:`state_for` names it for one instance."""

    server_id: str
    state: str


@dc.dataclass(frozen=True, slots=True)
class Outcome:
    """What a run did, or would do in check mode.

    ``volume`` is ``None`` only when check mode found no volume.
    """

    changed: bool
    volume: Volume | None


def provide_volume(
    store: VolumeStore, request: VolumeRequest, wait: WaitPolicy, *, check_mode: bool
) -> Outcome:
    """Create the volume if it is missing, and attach it to the instance.

    A run that finds an unfinished attachment, for example after a timeout,
    waits for it. That run reports no change because it requests none.

    Two concurrent runs can each find no volume and each create one, because
    the service has no conditional creation. The next run then refuses the
    ambiguous name rather than choosing.

    Parameters
    ----------
    store : VolumeStore
        Holds the volumes.
    request : VolumeRequest
        Describes the volume and its instance.
    wait : WaitPolicy
        Limits and times each wait.
    check_mode : bool
        Whether to report the change without making it.

    Returns
    -------
    Outcome
        Whether anything changed, and the volume.

    Raises
    ------
    BlockStorageError
        If the existing volume is unsuitable, the service refuses a request, or
        a wait fails.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the helpers.
    volume = require_suitable(store.fetch_named(request.name), request)
    is_claimed = volume is not None and request.server_id in volume.owners
    if check_mode:
        return Outcome(changed=not is_claimed, volume=volume)
    if volume is None:
        volume = store.create(request)
    if not is_claimed:
        wait_for_state(store, volume, Goal(request.server_id, AVAILABLE), wait)
        store.attach(volume.identifier, request.server_id)
    attached = wait_for_state(store, volume, Goal(request.server_id, ATTACHED), wait)
    return Outcome(changed=not is_claimed, volume=attached)


def state_for(volume: Volume, server_id: str) -> str:
    """Combine a volume's status with that of one instance's attachment.

    Parameters
    ----------
    volume : Volume
        The volume.
    server_id : str
        The instance.

    Returns
    -------
    str
        ``error`` if either has failed, and ``attached`` only once the
        instance can use the volume. Otherwise the status that is still short
        of that.

    Examples
    --------
    >>> volume = Volume("volume-1", "data", 10, "in_use", {"server-1": "attaching"})
    >>> state_for(volume, "server-1")
    'attaching'
    >>> state_for(volume, "server-2")
    'in_use'
    """
    attachment = volume.owners.get(server_id)
    if ERROR in {volume.status, attachment}:
        return ERROR
    if volume.status != IN_USE or attachment is None:
        return volume.status
    return attachment


def require_suitable(
    matches: cabc.Sequence[Volume], request: VolumeRequest
) -> Volume | None:
    """Refuse any existing volume that may not be the one requested.

    Parameters
    ----------
    matches : Sequence[Volume]
        The volumes that have the requested name.
    request : VolumeRequest
        Describes the volume and its instance.

    Returns
    -------
    Volume | None
        The volume to use, or ``None`` when there is none.

    Raises
    ------
    BlockStorageError
        If there are several volumes, the size differs, another resource uses
        the volume, or the volume or its attachment has failed.

    Examples
    --------
    >>> request = VolumeRequest("data", 10, 5000, (), "server-1")
    >>> require_suitable([], request) is None
    True
    >>> volume = Volume("volume-1", "data", 10, "available", {})
    >>> require_suitable([volume], request) is volume
    True
    """
    if not matches:
        return None
    if len(matches) > 1:
        msg = f"{len(matches)} volumes are named {request.name}"
        raise BlockStorageError(msg)
    volume = matches[0]
    problem = _find_problem(volume, request)
    if problem is not None:
        raise BlockStorageError(problem)
    return volume


def _find_problem(volume: Volume, request: VolumeRequest) -> str | None:
    """Explain why an existing volume cannot serve the request.

    Returns
    -------
    str | None
        The error message, or ``None`` for a suitable volume.
    """
    if volume.size_gb != request.size_gb:
        return (
            f"volume {request.name} holds {volume.size_gb:g} GB, not "
            f"{request.size_gb} GB; this module does not resize volumes"
        )
    if volume.owners.keys() - {request.server_id}:
        return f"volume {request.name} is attached to another resource"
    if state_for(volume, request.server_id) == ERROR:
        return _failure(volume)
    return None


def _failure(volume: Volume) -> str:
    """Describe a volume that needs an operator's attention.

    Returns
    -------
    str
        The error message.
    """
    return f"volume {volume.name} or its attachment has the error status"


def wait_for_state(
    store: VolumeStore, volume: Volume, goal: Goal, wait: WaitPolicy
) -> Volume:
    """Poll the volume until it reaches a state.

    Parameters
    ----------
    store : VolumeStore
        Holds the volume.
    volume : Volume
        The volume to wait for.
    goal : Goal
        The state to wait for, and the instance whose attachment counts.
    wait : WaitPolicy
        Limits and times the wait.

    Returns
    -------
    Volume
        The volume once it has the state.

    Raises
    ------
    BlockStorageError
        If the volume or its attachment fails, or the wait times out.
    """
    deadline = wait.now() + wait.timeout
    while True:
        current = store.fetch(volume.identifier)
        state = state_for(current, goal.server_id)
        if state == goal.state:
            return current
        if state == ERROR:
            raise BlockStorageError(_failure(current))
        remaining = deadline - wait.now()
        if remaining <= 0:
            msg = (
                f"volume {volume.name} is {state}, not {goal.state}, "
                f"after {wait.timeout:g} seconds"
            )
            raise BlockStorageError(msg)
        wait.sleep(min(POLL_SECONDS, remaining))
