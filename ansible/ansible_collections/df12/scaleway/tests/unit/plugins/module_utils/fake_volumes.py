"""An in-memory volume store and a clock, for tests of the volume policy."""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from ansible_collections.df12.scaleway.plugins.module_utils import block_storage

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# A volume's status, and that of the requested instance's attachment if any.
type Reading = tuple[str, str | None]

REQUEST = block_storage.VolumeRequest(
    name="data",
    size_gb=10,
    perf_iops=5000,
    tags=(),
    server_id="server-1",
)
DETACHED = block_storage.Volume(
    identifier="volume-1",
    name="data",
    size_gb=10,
    status="available",
    owners={},
)


class FakeClock:
    """Time that passes only while something sleeps."""

    def __init__(self) -> None:
        """Start at an arbitrary moment."""
        self.time = 1000.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        """Advance the time and record the sleep."""
        self.sleeps.append(seconds)
        self.time += seconds

    def limit(self, timeout: float) -> block_storage.WaitPolicy:
        """Return a wait policy measured by this clock.

        Returns
        -------
        WaitPolicy
            A policy that never really sleeps.
        """
        return block_storage.WaitPolicy(
            timeout, now=lambda: self.time, sleep=self.sleep
        )


class FakeStore:
    """Hold volumes whose states are scripted, and record the changes."""

    def __init__(
        self,
        *volumes: block_storage.Volume,
        readings: cabc.Sequence[Reading | block_storage.Volume] = (),
    ) -> None:
        """Hold the volumes and what successive reads report.

        A reading is a pair of statuses, or a whole volume when something else
        about the volume changes.
        """
        self.volumes = list(volumes)
        self.readings = list(readings)
        self.changes: list[str] = []

    def fetch_named(self, name: str) -> list[block_storage.Volume]:
        """Return the volumes with the name.

        Returns
        -------
        list[Volume]
            The matches, as they were given.
        """
        return [volume for volume in self.volumes if volume.name == name]

    def fetch(self, identifier: str) -> block_storage.Volume:
        """Return the volume with the next state, repeating the last.

        Returns
        -------
        Volume
            The volume in its scripted state.
        """
        volume = next(item for item in self.volumes if item.identifier == identifier)
        reading = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
        if isinstance(reading, block_storage.Volume):
            return reading
        status, attachment = reading
        owners = {} if attachment is None else {REQUEST.server_id: attachment}
        return dc.replace(volume, status=status, owners=owners)

    def create(self, request: block_storage.VolumeRequest) -> block_storage.Volume:
        """Hold a new volume.

        Returns
        -------
        Volume
            The volume, still in creation.
        """
        self.changes.append(f"create {request.name}")
        volume = dc.replace(DETACHED, name=request.name, status="creating")
        self.volumes.append(volume)
        return volume

    def attach(self, identifier: str, server_id: str) -> None:
        """Record the attachment."""
        self.changes.append(f"attach {identifier} to {server_id}")
