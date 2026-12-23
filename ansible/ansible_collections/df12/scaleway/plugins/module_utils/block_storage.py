# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Find, create and attach Scaleway block storage volumes.

The functions here decide what a volume needs and wait for Scaleway to finish
it. They reach the API only through the :class:`Api` they are given.
"""

from __future__ import annotations

import dataclasses as dc
import time
import typing as typ

BYTES_PER_GB = 1_000_000_000
PAGE_SIZE = 100
POLL_SECONDS = 2

type Json = dict[str, typ.Any]


class BlockStorageError(Exception):
    """The volume cannot be brought to the requested state."""


class Api(typ.Protocol):
    """Send one request to the Scaleway API."""

    def __call__(self, method: str, path: str, body: Json | None = None) -> Json:
        """Return the decoded response."""


@dc.dataclass(frozen=True, slots=True)
class VolumeRequest:
    """The volume a caller wants."""

    zone: str
    project_id: str
    name: str
    size_gb: int
    perf_iops: int
    tags: tuple[str, ...]
    wait_timeout: float

    @property
    def collection_path(self) -> str:
        """The path that lists and creates volumes."""
        return f"/block/v1/zones/{self.zone}/volumes"


def find_volume(api: Api, request: VolumeRequest) -> Json | None:
    """Return the volume with exactly the requested name.

    Parameters
    ----------
    api : Api
        Sends requests.
    request : VolumeRequest
        Identifies the volume.

    Returns
    -------
    dict[str, Any] | None
        The volume, or ``None`` when there is none.

    Raises
    ------
    BlockStorageError
        If several volumes have the name, or the size differs.
    """
    matches = [
        volume
        for volume in _list_volumes(api, request)
        if volume["name"] == request.name
    ]
    if not matches:
        return None
    if len(matches) > 1:
        msg = f"{len(matches)} volumes are named {request.name}"
        raise BlockStorageError(msg)
    volume = matches[0]
    if volume["size"] != request.size_gb * BYTES_PER_GB:
        msg = (
            f"volume {request.name} holds {volume['size']} bytes, not "
            f"{request.size_gb} GB; this module does not resize volumes"
        )
        raise BlockStorageError(msg)
    return volume


def _list_volumes(api: Api, request: VolumeRequest) -> list[Json]:
    """Collect every page of the project's volumes in the zone.

    Returns
    -------
    list[dict[str, Any]]
        The volumes as the API describes them.
    """
    volumes: list[Json] = []
    page = 1
    while True:
        answer = api(
            "GET",
            f"{request.collection_path}?project_id={request.project_id}"
            f"&page={page}&page_size={PAGE_SIZE}",
        )
        volumes.extend(answer["volumes"])
        if not answer["volumes"] or len(volumes) >= answer["total_count"]:
            return volumes
        page += 1


def create_volume(api: Api, request: VolumeRequest) -> Json:
    """Create an empty volume.

    Parameters
    ----------
    api : Api
        Sends requests.
    request : VolumeRequest
        Describes the volume.

    Returns
    -------
    dict[str, Any]
        The volume, which may still be in creation.
    """
    return api(
        "POST",
        request.collection_path,
        {
            "name": request.name,
            "project_id": request.project_id,
            "perf_iops": request.perf_iops,
            "from_empty": {"size": request.size_gb * BYTES_PER_GB},
            "tags": list(request.tags),
        },
    )


def is_attached(volume: Json, server_id: str) -> bool:
    """Report whether the volume belongs to the instance.

    Parameters
    ----------
    volume : dict[str, Any]
        The volume as the API describes it.
    server_id : str
        The instance's identifier.

    Returns
    -------
    bool
        False when nothing uses the volume.

    Raises
    ------
    BlockStorageError
        If another resource uses the volume.

    Examples
    --------
    >>> is_attached({"name": "data", "references": []}, "server-1")
    False
    >>> reference = {"product_resource_id": "server-1"}
    >>> is_attached({"name": "data", "references": [reference]}, "server-1")
    True
    """
    owners = {
        reference["product_resource_id"] for reference in volume.get("references", [])
    }
    if owners - {server_id}:
        msg = f"volume {volume['name']} is attached to another resource"
        raise BlockStorageError(msg)
    return bool(owners)


def attach_volume(api: Api, zone: str, server_id: str, volume_id: str) -> None:
    """Attach the volume to the instance as a data volume.

    Parameters
    ----------
    api : Api
        Sends requests.
    zone : str
        The zone of both resources.
    server_id : str
        The instance's identifier.
    volume_id : str
        The volume's identifier.
    """
    api(
        "POST",
        f"/instance/v1/zones/{zone}/servers/{server_id}/attach-volume",
        {"volume_id": volume_id, "volume_type": "sbs_volume", "boot": False},
    )


def wait_for_status(
    api: Api, request: VolumeRequest, volume_id: str, status: str
) -> Json:
    """Poll the volume until it reaches a status.

    Parameters
    ----------
    api : Api
        Sends requests.
    request : VolumeRequest
        Locates the volume and limits the wait.
    volume_id : str
        The volume's identifier.
    status : str
        The status to wait for.

    Returns
    -------
    dict[str, Any]
        The volume once it has the status.

    Raises
    ------
    BlockStorageError
        If the volume fails or the wait times out.
    """
    deadline = time.monotonic() + request.wait_timeout
    while True:
        volume = api("GET", f"{request.collection_path}/{volume_id}")
        if volume["status"] == status:
            return volume
        if volume["status"] == "error":
            msg = f"volume {request.name} entered the error status"
            raise BlockStorageError(msg)
        if time.monotonic() >= deadline:
            msg = (
                f"volume {request.name} is {volume['status']}, not {status}, "
                f"after {request.wait_timeout:g} seconds"
            )
            raise BlockStorageError(msg)
        time.sleep(POLL_SECONDS)
