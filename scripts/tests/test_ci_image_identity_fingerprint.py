"""The fingerprint rejects image tags as a substitute for resolved identity."""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import ci_run_inventory as inventory
from ci_environment_fingerprint import (
    LOG_DIRECTORY_ENV,
    UNAVAILABLE,
    collect_fingerprint,
    render_fingerprint,
)
from ci_environment_fingerprint_fixtures import (
    write_image_identity_record,
    write_recorded_run,
)
from ci_image_identity import IMAGE_IDENTITIES_FILENAME

if typ.TYPE_CHECKING:
    import pytest


def _run_with_identity_file(parent: Path) -> Path:
    """Write a completed run and its matching image-identity evidence."""
    run = write_recorded_run(parent)
    write_image_identity_record(run, inventory.scenario_images() or ())
    return run


def test_the_fingerprint_publishes_resolved_image_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each declared image retains its content ID and registry digest."""
    run = _run_with_identity_file(tmp_path)
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(run))
    monkeypatch.setenv("MOLECULE_INSTANCE_SUFFIX", "ci-38210798377-2")
    expected = {
        image: {
            "id": f"{index + 1:064x}",
            "digest": f"sha256:{index + 1:064x}",
        }
        for index, image in enumerate(inventory.scenario_images() or ())
    }

    fingerprint = collect_fingerprint()

    assert fingerprint["scenario_image_identities"] == expected, (
        "mutable image references are accompanied by the resolved identities"
    )


def test_a_missing_identity_file_cannot_establish_comparability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run with tags alone reports identity evidence as unavailable."""
    run = write_recorded_run(tmp_path)
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(run))
    monkeypatch.setenv("MOLECULE_INSTANCE_SUFFIX", "ci-38210798377-2")

    assert collect_fingerprint()["scenario_image_identities"] == UNAVAILABLE, (
        "missing image identity evidence cannot be inferred from tags"
    )


def test_a_missing_registry_digest_keeps_the_valid_image_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A registry digest is optional when the immutable Podman ID is present."""
    run = _run_with_identity_file(tmp_path)
    images = inventory.scenario_images() or ()
    records = {
        image: {"id": f"{index + 1:064x}", "digest": "unavailable"}
        for index, image in enumerate(images)
    }
    (run / IMAGE_IDENTITIES_FILENAME).write_text(
        json.dumps({"schema_version": 1, "images": records}), encoding="utf-8"
    )
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(run))
    monkeypatch.setenv("MOLECULE_INSTANCE_SUFFIX", "ci-38210798377-2")

    identities = collect_fingerprint()["scenario_image_identities"]

    assert identities == records, (
        "a missing registry digest must not discard a usable content-addressed ID"
    )


def test_a_stale_identity_inventory_cannot_describe_the_current_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Records for another image set are refused rather than partially reused."""
    run = _run_with_identity_file(tmp_path)
    (run / IMAGE_IDENTITIES_FILENAME).write_text(
        json.dumps({
            "schema_version": 1,
            "images": {"stale:tag": {"id": f"{1:064x}", "digest": "unavailable"}},
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(run))
    monkeypatch.setenv("MOLECULE_INSTANCE_SUFFIX", "ci-38210798377-2")

    assert collect_fingerprint()["scenario_image_identities"] == UNAVAILABLE, (
        "a stale sidecar cannot be attached to current scenario references"
    )


def test_unbounded_identity_values_are_redacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only bounded content-addressed values enter the published fingerprint."""
    run = _run_with_identity_file(tmp_path)
    images = inventory.scenario_images() or ()
    records = {
        image: {
            "id": "secret-host-path/with-arbitrary-data",
            "digest": f"sha256:{index + 1:064x}",
        }
        for index, image in enumerate(images)
    }
    (run / IMAGE_IDENTITIES_FILENAME).write_text(
        json.dumps({"schema_version": 1, "images": records}), encoding="utf-8"
    )
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(run))
    monkeypatch.setenv("MOLECULE_INSTANCE_SUFFIX", "ci-38210798377-2")

    fingerprint = collect_fingerprint()
    identities = fingerprint["scenario_image_identities"]
    report = render_fingerprint(fingerprint)

    assert isinstance(identities, dict), "the identity mapping keeps its bounded shape"
    assert all(
        isinstance(record, dict) and record.get("id") == UNAVAILABLE
        for record in identities.values()
    ), "malformed image IDs are explicitly unavailable"
    assert "secret-host-path" not in report, "arbitrary local values are redacted"
