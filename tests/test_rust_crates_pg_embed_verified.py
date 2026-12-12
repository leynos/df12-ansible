"""The pg-embed-setup-unpriv install refuses an archive its sidecar disowns.

``tasks/pg_embed.yml`` is run through ``ansible-playbook`` on localhost
against a release tree served over ``file://``. Both directions are driven:
an archive matching its ``.sha256`` sidecar is installed, and one whose
sidecar names another digest fails the converge with nothing installed. A
third case shows an already-installed pinned version is left alone.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tarfile
import typing as typ
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/rust_crates/tasks/pg_embed.yml"
)
VERSION = "0.5.2"
TARGET = "x86_64-unknown-linux-gnu"
STEM = f"pg-embed-setup-unpriv-{TARGET}-v{VERSION}"
BINARIES = ("pg_embedded_setup_unpriv", "pg_worker")
REPORTED = f"pg-embed-setup-unpriv {VERSION}"


class Release(typ.NamedTuple):
    """A fixture release tree and the Cargo bin directory it installs into."""

    base: Path
    bin_dir: Path


def _script(path: Path) -> None:
    """Write an executable reporting the pinned version."""
    path.write_text(f'#!/usr/bin/env sh\necho "{REPORTED}"\n', encoding="utf-8")
    path.chmod(0o755)


def _write_release(tmp_path: Path, *, sidecar_matches: bool) -> Release:
    """Build the archive and its sidecar, honest or not."""
    staging = tmp_path / "staging" / STEM
    staging.mkdir(parents=True)
    for name in BINARIES:
        _script(staging / name)
    release_dir = tmp_path / "release" / f"v{VERSION}"
    release_dir.mkdir(parents=True)
    archive = release_dir / f"{STEM}.tgz"
    with tarfile.open(archive, "w:gz") as bundle:
        bundle.add(staging, arcname=STEM)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if not sidecar_matches:
        digest = hashlib.sha256(b"a different archive").hexdigest()
    (release_dir / f"{STEM}.tgz.sha256").write_text(
        f"{digest}  {STEM}.tgz\n", encoding="utf-8"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    return Release(base=tmp_path / "release", bin_dir=bin_dir)


def _converge(
    tmp_path: Path, release: Release, *extra: str
) -> subprocess.CompletedProcess[str]:
    """Run the task file once against the fixture release."""
    playbook = tmp_path / "playbook.yml"
    playbook.write_text(
        f"""- hosts: localhost
  gather_facts: false
  vars:
    ansible_architecture: x86_64
    rust_crates_pg_embed_version: "{VERSION}"
    rust_crates_pg_embed_release_base: "file://{release.base}"
    rust_crates_pg_embed_targets:
      x86_64: {TARGET}
    rust_crates_cargo_bin_dir: "{release.bin_dir}"
    # One attempt: a mismatch is deterministic, so retrying only slows the case.
    rust_crates_download_timeout: 30
    rust_crates_download_retries: 1
    rust_crates_download_delay: 1
  tasks:
    - ansible.builtin.import_tasks: {TASKS}
""",
        encoding="utf-8",
    )
    env = {**os.environ, "ANSIBLE_LOCAL_TEMP": str(tmp_path / "ansible-tmp")}
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ansible.cli.playbook",
            "-i",
            "localhost,",
            "-c",
            "local",
            *extra,
            str(playbook),
        ],
        check=False,
        env=env,
        text=True,
        capture_output=True,
        timeout=180,
    )


def test_a_matching_archive_is_installed(tmp_path: Path) -> None:
    """The sidecar's digest matches, so both executables land in the bin dir."""
    release = _write_release(tmp_path, sidecar_matches=True)
    result = _converge(tmp_path, release)
    assert result.returncode == 0, result.stdout + result.stderr
    for name in BINARIES:
        installed = release.bin_dir / name
        assert installed.is_file(), f"{name} must be installed"
        assert os.access(installed, os.X_OK), f"{name} must be executable"


def test_a_mismatched_archive_is_refused(tmp_path: Path) -> None:
    """The sidecar names another digest, so the converge fails and installs nothing."""
    release = _write_release(tmp_path, sidecar_matches=False)
    result = _converge(tmp_path, release)
    output = result.stdout + result.stderr
    assert result.returncode != 0, f"a mismatched archive must fail: {output}"
    assert "checksum" in output.lower(), f"the failure must name the checksum: {output}"
    installed = sorted(path.name for path in release.bin_dir.iterdir())
    assert installed == [], f"nothing may be installed, found {installed}"


def test_the_pinned_version_already_installed_is_left_alone(tmp_path: Path) -> None:
    """With the pinned version present, no archive is fetched at all.

    The release tree carries a mismatched sidecar, so any download would fail
    the converge; success therefore means the probe skipped the install.
    """
    release = _write_release(tmp_path, sidecar_matches=False)
    for name in BINARIES:
        _script(release.bin_dir / name)
    result = _converge(tmp_path, release)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("reported", ["pg-embed-setup-unpriv 0.5.1", ""])
def test_a_wrong_or_broken_install_is_replaced(tmp_path: Path, reported: str) -> None:
    """A stale version, or an executable that reports nothing, is reinstalled."""
    release = _write_release(tmp_path, sidecar_matches=True)
    stale = release.bin_dir / "pg_embedded_setup_unpriv"
    stale.write_text(f'#!/usr/bin/env sh\necho "{reported}"\n', encoding="utf-8")
    stale.chmod(0o755)
    result = _converge(tmp_path, release)
    assert result.returncode == 0, result.stdout + result.stderr
    probe = subprocess.run([str(stale)], capture_output=True, text=True, check=False)
    assert probe.stdout.strip() == REPORTED, (
        f"expected a reinstall, got {probe.stdout!r}"
    )


@pytest.mark.parametrize("state", ["missing", "not-executable"])
def test_an_unusable_worker_is_repaired(tmp_path: Path, state: str) -> None:
    """The pinned main executable does not vouch for a missing or inert worker."""
    release = _write_release(tmp_path, sidecar_matches=True)
    _script(release.bin_dir / "pg_embedded_setup_unpriv")
    if state == "not-executable":
        _script(release.bin_dir / "pg_worker")
        (release.bin_dir / "pg_worker").chmod(0o644)
    result = _converge(tmp_path, release)
    assert result.returncode == 0, result.stdout + result.stderr
    worker = release.bin_dir / "pg_worker"
    assert os.access(worker, os.X_OK), "pg_worker must be reinstalled executable"


def test_check_mode_reports_the_install_and_changes_nothing(tmp_path: Path) -> None:
    """Check mode on a bare host reports the pending install without failing.

    The staging directory never exists in check mode, so an install block that
    still ran would fail on the missing path.
    """
    release = _write_release(tmp_path, sidecar_matches=True)
    result = _converge(tmp_path, release, "--check")
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "Would install pg-embed-setup-unpriv" in output, output
    assert not list(release.bin_dir.iterdir()), "check mode must install nothing"
