"""The pull measurement's records, and the report they are rendered into.

The vocabulary a run reports in, kept apart from the scenario tree it was
discovered from. Discovery reads YAML and a directory tree and can fail on
either; this module is arithmetic over readings already taken, and cannot
fail at all. Splitting them keeps the module that can refuse a tree separate
from the one that only formats what it was handed.

The records live here rather than beside the measurement because they are
what the report is written from. :mod:`ci_image_store` takes the readings,
:mod:`ci_podman_store` runs Podman, and :mod:`ci_scenario_images` decides
which images a run should pull.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = ["ImagePull", "Measurement", "StoreReading", "render_report"]

BYTES_PER_MEBIBYTE: typ.Final = 1024**2


@dataclasses.dataclass(frozen=True, slots=True)
class ImagePull:
    """What one image cost to pull.

    Attributes
    ----------
    image
        The image reference as a scenario declares it.
    seconds
        Elapsed time for the pull alone, measured across the Podman
        invocation rather than taken from the step's own duration, which
        would fold every image into one figure.
    size_bytes
        The image's size in the store afterwards, as Podman reports it.
    image_id
        The content-addressed image ID Podman reports, or ``None`` when the
        installed Podman version does not expose it.
    digest
        The registry digest Podman reports, or ``None`` when unavailable.
    """

    image: str
    seconds: float
    size_bytes: int
    image_id: str | None = None
    digest: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class StoreReading:
    """The state of the image store after the pulls.

    Attributes
    ----------
    images
        How many image references the store holds, the pulled ones included.
        An image carrying two tags is counted once per tag, because the
        listing is keyed by reference. A store holding more than the
        scenarios need is the case where an archive would carry weight
        nothing uses.
    size_bytes
        The sum of the sizes Podman reports for those images. Layers shared
        between images are counted once per image, so this is an upper bound
        on what an archive of the store would hold.
    """

    images: int
    size_bytes: int


@dataclasses.dataclass(frozen=True, slots=True)
class Measurement:
    """One run's pull measurement.

    Attributes
    ----------
    pulls
        What each image cost, in the order the images were pulled.
    store
        The store's state once every pull had finished, which is the state
        the scenarios start from.
    """

    pulls: tuple[ImagePull, ...]
    store: StoreReading


def _mebibytes(size_bytes: int) -> float:
    """Convert a byte count to mebibytes.

    Parameters
    ----------
    size_bytes
        The count to convert.

    Returns
    -------
    float
        The same quantity in mebibytes.
    """
    return size_bytes / BYTES_PER_MEBIBYTE


def render_report(pulls: cabc.Sequence[ImagePull], store: StoreReading) -> str:
    """Render the pull measurement as text.

    Parameters
    ----------
    pulls
        One entry per image pulled, in the order they were pulled.
    store
        The store's state afterwards.

    Returns
    -------
    str
        One line per image, then the total pull time and the store reading.
        The totals are written even when nothing was pulled, because a run
        that pulled nothing is a finding rather than an empty report.
    """
    lines = [
        f"image pull: {pull.image} {pull.seconds:.1f} s "
        f"{_mebibytes(pull.size_bytes):.1f} MiB"
        for pull in pulls
    ]
    total_seconds = sum(pull.seconds for pull in pulls)
    lines.extend((
        f"image pull total: {total_seconds:.1f} s over {len(pulls)} images",
        (
            f"image store after the pull: {_mebibytes(store.size_bytes):.1f} MiB "
            f"across {store.images} references"
        ),
    ))
    return "\n".join(lines)
