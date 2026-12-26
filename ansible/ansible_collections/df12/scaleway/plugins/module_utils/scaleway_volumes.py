# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Hold block storage volumes in Scaleway.

:class:`ScalewayVolumes` is the only place that knows Scaleway's paths, field
names and pagination. It translates them to and from the types of
``block_storage``, and sends requests through the :class:`Send` it is given. An
answer that lacks a field it reads, or gives one another type, is a
``BlockStorageError``.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ
import urllib.parse

from ansible_collections.df12.scaleway.plugins.module_utils import block_storage

BYTES_PER_GB = 1_000_000_000
PAGE_SIZE = 100
DETACHED = "detached"

type Json = dict[str, typ.Any]


class Send(typ.Protocol):
    """Send one authenticated request to the Scaleway API."""

    def __call__(self, method: str, path: str, body: Json | None = None) -> Json:
        """Return the decoded response, or raise ``BlockStorageError``."""


@dc.dataclass(frozen=True, slots=True)
class ScalewayVolumes:
    """The volumes of one Scaleway project in one zone."""

    send: Send
    zone: str
    project_id: str

    @property
    def _collection_path(self) -> str:
        """The path that lists and creates volumes."""
        return f"/block/v1/zones/{self.zone}/volumes"

    def fetch_named(self, name: str) -> list[block_storage.Volume]:
        """Read every page of the project's volumes and keep exact matches.

        Returns
        -------
        list[Volume]
            The volumes with the name.
        """
        listed: list[Json] = []
        page = 1
        while True:
            query = urllib.parse.urlencode({
                "project_id": self.project_id,
                "page": page,
                "page_size": PAGE_SIZE,
            })
            answer = self.send("GET", f"{self._collection_path}?{query}")
            volumes = _read(answer, "volumes", list)
            total = _read(answer, "total_count", int)
            listed.extend(volumes)
            if not volumes or len(listed) >= total:
                return [
                    _parse_volume(item)
                    for item in listed
                    if _read(item, "name", str) == name
                ]
            page += 1

    def fetch(self, identifier: str) -> block_storage.Volume:
        """Read one volume.

        Returns
        -------
        Volume
            Its current state.
        """
        return _parse_volume(self.send("GET", f"{self._collection_path}/{identifier}"))

    def create(self, request: block_storage.VolumeRequest) -> block_storage.Volume:
        """Request an empty volume.

        Returns
        -------
        Volume
            The volume, which may still be in creation.
        """
        body = {
            "name": request.name,
            "project_id": self.project_id,
            "perf_iops": request.perf_iops,
            "from_empty": {"size": request.size_gb * BYTES_PER_GB},
            "tags": list(request.tags),
        }
        return _parse_volume(self.send("POST", self._collection_path, body))

    def attach(self, identifier: str, server_id: str) -> None:
        """Request the attachment of a data volume."""
        self.send(
            "POST",
            f"/instance/v1/zones/{self.zone}/servers/{server_id}/attach-volume",
            {"volume_id": identifier, "volume_type": "sbs_volume", "boot": False},
        )


def _read[T](answer: object, field: str, kind: type[T]) -> T:
    """Read a field of an answer, and check its type.

    Parameters
    ----------
    answer : object
        The decoded JSON value that should be an object with the field.
    field : str
        The field's name.
    kind : type
        The type that decoding must have given the field.

    Returns
    -------
    T
        The field's value.

    Raises
    ------
    BlockStorageError
        If the field is missing or has another type.

    Examples
    --------
    >>> _read({"size": 10}, "size", int)
    10
    """
    value: typ.Any = answer.get(field) if isinstance(answer, dict) else None
    # An exact match, because a boolean is an instance of ``int``.
    if type(value) is not kind:
        msg = f"the Scaleway API gave an answer without a usable {field!r} field"
        raise block_storage.BlockStorageError(msg)
    return value


def _parse_volume(answer: Json) -> block_storage.Volume:
    """Translate Scaleway's description of a volume.

    Scaleway calls an attachment a reference. One that is already detached no
    longer uses the volume.

    Parameters
    ----------
    answer : dict[str, Any]
        The volume as the API describes it.

    Returns
    -------
    Volume
        The same volume in the terms of ``block_storage``.

    Raises
    ------
    BlockStorageError
        If the size is too large to convert, or a field cannot be read.

    Examples
    --------
    >>> volume = _parse_volume({
    ...     "id": "volume-1",
    ...     "name": "data",
    ...     "size": 10_000_000_000,
    ...     "status": "in_use",
    ...     "references": [
    ...         {"product_resource_id": "server-1", "status": "attached"},
    ...         {"product_resource_id": "server-2", "status": "detached"},
    ...     ],
    ... })
    >>> volume.size_gb, volume.owners
    (10.0, {'server-1': 'attached'})
    """
    identifier = _read(answer, "id", str)
    try:
        size_gb = _read(answer, "size", int) / BYTES_PER_GB
    except OverflowError as error:
        msg = "the Scaleway API gave a volume size that is out of range"
        raise block_storage.BlockStorageError(msg) from error
    references = _read(answer, "references", list) if "references" in answer else []
    return block_storage.Volume(
        identifier=identifier,
        name=_read(answer, "name", str),
        size_gb=size_gb,
        status=_read(answer, "status", str),
        owners={
            _read(reference, "product_resource_id", str): status
            for reference in references
            if (status := _read(reference, "status", str)) != DETACHED
        },
    )


def device_path(volume: block_storage.Volume) -> str:
    """Name the stable path at which an instance sees a volume.

    Parameters
    ----------
    volume : Volume
        The attached volume.

    Returns
    -------
    str
        A path under ``/dev/disk/by-id``.

    Examples
    --------
    >>> volume = block_storage.Volume("1f2a", "data", 10, "in_use", {})
    >>> device_path(volume)
    '/dev/disk/by-id/scsi-0SCW_sbs_volume-1f2a'
    """
    return f"/dev/disk/by-id/scsi-0SCW_sbs_volume-{volume.identifier}"
