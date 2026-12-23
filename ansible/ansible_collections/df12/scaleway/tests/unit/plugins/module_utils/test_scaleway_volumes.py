"""Tests of the translation between volumes and Scaleway's API."""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.scaleway.plugins.module_utils import scaleway_volumes

VOLUME = {
    "id": "volume-1",
    "name": "data",
    "size": 10_500_000_000,
    "status": "available",
    "references": [],
}


class Recorder:
    """Answer requests from a script, and record them."""

    def __init__(self, *answers: dict[str, typ.Any]) -> None:
        """Hold the answers to successive requests."""
        self.answers = list(answers)
        self.requests: list[tuple[str, str, object]] = []

    def __call__(
        self, method: str, path: str, body: dict[str, typ.Any] | None = None
    ) -> dict[str, typ.Any]:
        """Record the request and return the next answer."""
        self.requests.append((method, path, body))
        return self.answers.pop(0)


def _store(send: Recorder) -> scaleway_volumes.ScalewayVolumes:
    """Return the volumes of ``project-1`` in ``fr-par-1``."""
    return scaleway_volumes.ScalewayVolumes(send, "fr-par-1", "project-1")


def test_fetches_only_read() -> None:
    """Finding and reading volumes sends nothing but GET requests."""
    other = {**VOLUME, "name": "data-old"}
    send = Recorder(
        {"volumes": [other], "total_count": 2},
        {"volumes": [VOLUME], "total_count": 2},
        VOLUME,
    )
    store = _store(send)
    found = store.fetch_named("data")
    assert [volume.identifier for volume in found] == ["volume-1"], found
    assert store.fetch("volume-1") == found[0], "both reads describe one volume"
    base = "/block/v1/zones/fr-par-1/volumes"
    query = "project_id=project-1&page={}&page_size=100"
    paths = [f"{base}?{query.format(page)}" for page in (1, 2)] + [f"{base}/volume-1"]
    expected = [("GET", path, None) for path in paths]
    assert send.requests == expected, send.requests


def test_listing_that_shrinks_ends() -> None:
    """An empty page ends the listing even when the count promises more."""
    send = Recorder(
        {"volumes": [VOLUME], "total_count": 2}, {"volumes": [], "total_count": 2}
    )
    assert len(_store(send).fetch_named("data")) == 1, send.requests


def test_fractional_size_is_kept() -> None:
    """A size between whole units is not rounded into a match."""
    volume = _store(Recorder(VOLUME)).fetch("volume-1")
    assert volume.size_gb == pytest.approx(10.5), volume
