"""Retain and validate the resolved identities behind scenario image tags."""

from __future__ import annotations

import json
import re
import typing as typ

from ci_run_records import UNAVAILABLE

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from ci_pull_report import Measurement

__all__ = [
    "IMAGE_IDENTITIES_FILENAME",
    "ImageIdentityPublicationError",
    "read_image_identities",
    "write_image_identities",
]

IMAGE_IDENTITIES_FILENAME: typ.Final[str] = "scenario-image-identities.json"
_IMAGE_ID_PATTERN: typ.Final[re.Pattern[str]] = re.compile(
    r"(?:sha256:)?[0-9a-f]{64}", re.IGNORECASE
)
_IMAGE_DIGEST_PATTERN: typ.Final[re.Pattern[str]] = re.compile(
    r"[a-z][a-z0-9+._-]{0,31}:[0-9a-f]{32,128}", re.IGNORECASE
)

type ImageIdentities = dict[str, dict[str, str]]


class ImageIdentityPublicationError(RuntimeError):
    """The resolved image identities could not be retained beside the logs."""


def write_image_identities(measurement: Measurement, destination: Path) -> None:
    """Write the bounded identities from the post-pull image-store reading.

    Parameters
    ----------
    measurement
        The pull results and resolved identities from one Podman listing.
    destination
        The retained evidence path beside the scenario logs.

    Raises
    ------
    ImageIdentityPublicationError
        When the destination cannot be created or written.
    """
    document = {
        "schema_version": 1,
        "images": {
            pull.image: {
                "id": pull.image_id or UNAVAILABLE,
                "digest": pull.digest or UNAVAILABLE,
            }
            for pull in measurement.pulls
        },
    }
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            json.dumps(document, sort_keys=True) + "\n", encoding="utf-8"
        )
    except OSError as error:
        message = f"could not write image identities to {destination}: {error}"
        raise ImageIdentityPublicationError(message) from error


def read_image_identities(
    directory: Path | None, images: cabc.Sequence[str]
) -> ImageIdentities | str:
    """Read validated image IDs and digests for exactly this scenario set.

    Parameters
    ----------
    directory
        The current run's retained log directory, or ``None`` when the lane
        did not provide one.
    images
        The ordered image references declared by the current scenario tree.

    Returns
    -------
    ImageIdentities or str
        A mapping from each reference to bounded content-addressed identity
        fields, or ``unavailable`` when the sidecar does not describe this
        inventory. Missing or malformed individual IDs and digests are marked
        unavailable in their own field.
    """
    if directory is None or not images:
        return UNAVAILABLE
    document = _read_identity_document(directory / IMAGE_IDENTITIES_FILENAME)
    if document is None:
        return UNAVAILABLE
    return _identities_for_document(document, images)


def _read_identity_document(path: Path) -> object | None:
    """Read the sidecar without making malformed evidence a reporting failure.

    Returns
    -------
    object or None
        The decoded JSON document, or ``None`` when the file cannot be read.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def _identities_for_document(
    document: object, images: cabc.Sequence[str]
) -> ImageIdentities | str:
    """Validate the document envelope and inventory before conversion.

    Returns
    -------
    ImageIdentities or str
        Validated identities, or the unavailable marker when the envelope
        does not describe this run.
    """
    if not isinstance(document, dict):
        return UNAVAILABLE
    if not _has_supported_schema(document):
        return UNAVAILABLE
    records = document.get("images")
    if not isinstance(records, dict):
        return UNAVAILABLE
    if set(records) != set(images):
        return UNAVAILABLE
    return _identities_for_images(records, images)


def _has_supported_schema(document: dict[str, object]) -> bool:
    """Accept only the current sidecar version, excluding boolean integers.

    Returns
    -------
    bool
        Whether the document declares schema version 1.
    """
    schema_version = document.get("schema_version")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        return False
    return schema_version == 1


def _identities_for_images(
    records: dict[str, object], images: cabc.Sequence[str]
) -> ImageIdentities | str:
    """Convert exactly the inventory's records to bounded identity fields.

    Returns
    -------
    ImageIdentities or str
        Per-image identity fields, or unavailable if a record is malformed.
    """
    identities: ImageIdentities = {}
    for image in images:
        record = records.get(image)
        if not isinstance(record, dict):
            return UNAVAILABLE
        identities[image] = {
            "id": _identity_value(record.get("id"), _IMAGE_ID_PATTERN),
            "digest": _identity_value(record.get("digest"), _IMAGE_DIGEST_PATTERN),
        }
    return identities


def _identity_value(value: object, pattern: re.Pattern[str]) -> str:
    """Keep only bounded content-addressed identifiers from the sidecar.

    Returns
    -------
    str
        The lower-case identifier or the unavailable marker.
    """
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        return UNAVAILABLE
    return value.lower()
