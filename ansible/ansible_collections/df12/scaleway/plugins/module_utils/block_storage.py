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
    number of bytes. ``owners`` identifies the resources that use the volume.
    """

    identifier: str
    name: str
    size_gb: float
    status: str
    owners: frozenset[str]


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
    if volume is not None and request.server_id in volume.owners:
        return Outcome(changed=False, volume=volume)
    if check_mode:
        return Outcome(changed=True, volume=volume)
    if volume is None:
        volume = store.create(request)
    wait_for_status(store, volume, AVAILABLE, wait)
    store.attach(volume.identifier, request.server_id)
    attached = wait_for_status(store, volume, IN_USE, wait)
    return Outcome(changed=True, volume=attached)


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
        If there are several volumes, the size differs, or another resource
        uses the volume.

    Examples
    --------
    >>> request = VolumeRequest("data", 10, 5000, (), "server-1")
    >>> require_suitable([], request) is None
    True
    >>> volume = Volume("volume-1", "data", 10, "available", frozenset())
    >>> require_suitable([volume], request) is volume
    True
    """
    if not matches:
        return None
    if len(matches) > 1:
        msg = f"{len(matches)} volumes are named {request.name}"
        raise BlockStorageError(msg)
    volume = matches[0]
    if volume.size_gb != request.size_gb:
        msg = (
            f"volume {request.name} holds {volume.size_gb:g} GB, not "
            f"{request.size_gb} GB; this module does not resize volumes"
        )
        raise BlockStorageError(msg)
    if volume.owners - {request.server_id}:
        msg = f"volume {request.name} is attached to another resource"
        raise BlockStorageError(msg)
    return volume


def wait_for_status(
    store: VolumeStore, volume: Volume, status: str, wait: WaitPolicy
) -> Volume:
    """Poll the volume until it reaches a status.

    Parameters
    ----------
    store : VolumeStore
        Holds the volume.
    volume : Volume
        The volume to wait for.
    status : str
        The status to wait for.
    wait : WaitPolicy
        Limits and times the wait.

    Returns
    -------
    Volume
        The volume once it has the status.

    Raises
    ------
    BlockStorageError
        If the volume fails or the wait times out.
    """
    deadline = wait.now() + wait.timeout
    while True:
        current = store.fetch(volume.identifier)
        if current.status == status:
            return current
        if current.status == ERROR:
            msg = f"volume {volume.name} entered the error status"
            raise BlockStorageError(msg)
        if wait.now() >= deadline:
            msg = (
                f"volume {volume.name} is {current.status}, not {status}, "
                f"after {wait.timeout:g} seconds"
            )
            raise BlockStorageError(msg)
        wait.sleep(POLL_SECONDS)
