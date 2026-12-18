"""Tests for the checksum the ``rust_glancer`` role verifies.

The role downloads a release only after resolving an audited SHA-256: the one
this collection pins for the platform, or one the consumer supplies. These tests
check the pins themselves and render the role's own resolution task.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

import pytest
from rust_glancer_expression_support import render_fact
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

ROLE = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/rust_glancer"
)

# Audited upstream tarball digests for release 0.5.3, recomputed by downloading
# each asset; the x86_64 value is also the one the tracking issue records.
X86_64_SHA256 = "9b17cbfec5143d36540339d6dfcfaf935ae4b061fa4ecdcc6188f1f0db1633d9"
AARCH64_SHA256 = "f639d14ea04f6f269c6acc72635cc71d9a57e41562e6e7fc08e527d39877e9fd"


def _defaults() -> dict[str, typ.Any]:
    """Load the role's defaults."""
    return typ.cast("dict[str, typ.Any]", load_yaml_mapping(ROLE / "defaults/main.yml"))


def test_checksums_are_pinned_for_every_target() -> None:
    """Each supported target has an audited 64-digit pin for the default release."""
    variables = typ.cast(
        "dict[str, typ.Any]", load_yaml_mapping(ROLE / "vars/main.yml")
    )
    pins = variables["rust_glancer_pinned_sha256"][_defaults()["rust_glancer_version"]]

    assert set(pins) == set(variables["rust_glancer_targets"]), (
        "every supported target needs a pinned checksum, and no other does"
    )
    assert pins["Linux-x86_64"] == X86_64_SHA256, "the x86_64 pin is the audited one"
    assert pins["Linux-aarch64"] == AARCH64_SHA256, "the aarch64 pin is the audited one"
    assert all(re.fullmatch(r"[0-9a-f]{64}", pin) for pin in pins.values()), (
        "a pin must be 64 lower-case hex digits"
    )


def test_the_download_is_verified_and_not_unpinned() -> None:
    """The tarball is fetched at a versioned URL with a SHA-256 checked on download."""
    download = find_yaml_task(
        load_yaml_tasks(ROLE / "tasks/binary.yml"),
        "Download the release tarball and verify its SHA-256",
    )
    arguments = task_module(download, "ansible.builtin.get_url")

    assert arguments["checksum"] == "sha256:{{ rust_glancer_expected_sha256 }}", (
        "the download must be verified against the checksum the role resolved"
    )
    assert "/v{{ rust_glancer_version }}/" in str(arguments["url"]), (
        "the URL must name the pinned release, never 'latest'"
    )
    assert "latest" not in (ROLE / "tasks/binary.yml").read_text(encoding="utf-8"), (
        "no task may follow an unpinned release"
    )


def _resolved_sha256(explicit: str, version: str, architecture: str) -> str:
    """Resolve the checksum the role would verify, with the role's own task."""
    variables = typ.cast(
        "dict[str, typ.Any]", load_yaml_mapping(ROLE / "vars/main.yml")
    )
    return render_fact(
        "platform.yml",
        "Resolve the release target and its checksum",
        "rust_glancer_expected_sha256",
        {
            "rust_glancer_sha256": explicit,
            "rust_glancer_version": version,
            "rust_glancer_targets": variables["rust_glancer_targets"],
            "rust_glancer_pinned_sha256": variables["rust_glancer_pinned_sha256"],
            "ansible_system": "Linux",
            "ansible_architecture": architecture,
        },
    )


@pytest.mark.parametrize(
    ("architecture", "pin"),
    [("x86_64", X86_64_SHA256), ("aarch64", AARCH64_SHA256)],
)
def test_the_pinned_checksum_is_used_when_none_is_given(
    architecture: str, pin: str
) -> None:
    """With no explicit checksum, the audited pin for the platform is verified.

    Parameters
    ----------
    architecture : str
        The host's CPU architecture.
    pin : str
        The audited digest for that architecture.
    """
    assert _resolved_sha256("", "0.5.3", architecture) == pin, (
        "the pinned digest for the platform must be the one verified"
    )


def test_an_explicit_checksum_wins_and_an_unpinned_release_has_none() -> None:
    """A consumer's checksum is normalised and used; no pin means no checksum."""
    assert _resolved_sha256(f"  {'AB' * 32} ", "0.5.3", "x86_64") == "ab" * 32, (
        "an explicit checksum must win, trimmed and lower-cased"
    )
    assert not _resolved_sha256("", "0.9.9", "x86_64"), (
        "an unpinned release must resolve to no checksum, which the role refuses"
    )
