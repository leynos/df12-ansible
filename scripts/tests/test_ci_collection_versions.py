"""Distinguish installed callback collections from requested requirements."""

import json
from pathlib import Path

import pytest
from ci_environment_fingerprint import (
    LOG_DIRECTORY_ENV,
    UNAVAILABLE,
    collect_fingerprint,
)
from ci_environment_fingerprint_fixtures import requirements_pins
from molecule_collection_fixtures import install_collection
from molecule_collection_record import (
    COLLECTIONS_PATH_ENV,
    RECORDED_COLLECTIONS,
    read_collection_version,
)
from molecule_toolchain_record import RECORD_NAME, record


def test_the_record_measures_profile_collections_in_search_order(
    tmp_path: Path,
) -> None:
    """The first installed manifest supplies each executed collection version."""
    root = install_collection(tmp_path / "first")
    second = install_collection(tmp_path / "second")
    for parent, version in ((root, "9.9.1"), (second, "2.2.0")):
        collection = parent / "ansible" / "posix"
        collection.mkdir(parents=True)
        (collection / "MANIFEST.json").write_text(
            json.dumps({"collection_info": {"version": version}}), encoding="utf-8"
        )

    document = record({COLLECTIONS_PATH_ENV: f"{root}:{second}"})

    versions = document["collection_versions"]
    assert isinstance(versions, dict), "installed versions must be a named mapping"
    assert versions["ansible.posix"] == "9.9.1", (
        "the callback version must come from the effective collection search order"
    )
    assert str(tmp_path) not in json.dumps(document), (
        "collection provenance must not publish runner paths"
    )


def test_fingerprint_separates_installed_collections_from_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A resolver mismatch must stay visible rather than inheriting the pin."""
    (tmp_path / RECORD_NAME).write_text(
        json.dumps({"collection_versions": {"ansible.posix": "9.9.1"}}),
        encoding="utf-8",
    )
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(tmp_path))

    fingerprint = collect_fingerprint()

    versions, pins = fingerprint["collection_versions"], fingerprint["collection_pins"]
    assert isinstance(versions, dict), "installed versions must be a named mapping"
    assert isinstance(pins, dict), "requirements pins must be a separate named mapping"
    assert versions["ansible.posix"] == "9.9.1", (
        "executed collection versions must come from the retained record"
    )
    assert pins["ansible.posix"] == requirements_pins()["ansible.posix"], (
        "the requirement must be published separately from the installed version"
    )


def test_a_shadowing_source_checkout_cannot_borrow_a_later_version(
    tmp_path: Path,
) -> None:
    """An earlier collection without a manifest makes its version unavailable."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    for root in (first, second):
        (root / "ansible/posix").mkdir(parents=True)
    (second / "ansible/posix/MANIFEST.json").write_text(
        json.dumps({"collection_info": {"version": "2.2.0"}}), encoding="utf-8"
    )

    assert read_collection_version([first, second], "ansible.posix") is None, (
        "a later manifest cannot establish the version of the effective first copy"
    )


def test_unrecorded_collection_versions_are_not_inferred_from_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An older toolchain record has no installed callback-version evidence."""
    (tmp_path / RECORD_NAME).write_text("{}", encoding="utf-8")
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(tmp_path))

    fingerprint = collect_fingerprint()

    assert fingerprint["collection_versions"] == dict.fromkeys(
        RECORDED_COLLECTIONS, UNAVAILABLE
    ), "missing measurements must not inherit collection requirements"


def test_collection_record_fields_are_allowlisted_before_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retained record cannot widen the published fingerprint schema."""
    (tmp_path / RECORD_NAME).write_text(
        json.dumps({
            "collection_versions": {"ansible.posix": "2.2.0", "private.path": "/secret"}
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(tmp_path))

    assert collect_fingerprint()["collection_versions"] == {
        **dict.fromkeys(RECORDED_COLLECTIONS, UNAVAILABLE),
        "ansible.posix": "2.2.0",
    }, "only fixed collection names and measured text values may be published"


def test_an_unexaminable_first_copy_cannot_borrow_a_later_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first copy whose status cannot be read is not treated as absent."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    (second / "ansible/posix").mkdir(parents=True)
    (second / "ansible/posix/MANIFEST.json").write_text(
        json.dumps({"collection_info": {"version": "2.2.0"}}), encoding="utf-8"
    )
    blocked = first / "ansible/posix"
    original = Path.stat

    def stat(path: Path, *, follow_symlinks: bool = True) -> object:
        """Refuse to examine the first copy's directory."""
        if path == blocked:
            message = "not permitted"
            raise PermissionError(message)
        return original(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", stat)
    assert read_collection_version([first, second], "ansible.posix") is None, (
        "a copy that cannot be examined must not let a later copy stand in"
    )
