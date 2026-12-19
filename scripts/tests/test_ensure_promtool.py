"""Tests for the pinned promtool installer, with no network access."""

from __future__ import annotations

import hashlib
import io
import tarfile
import typing as typ

import ensure_promtool
import pytest

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib


def _archive(directory: pathlib.Path, *, member: str | None = None) -> pathlib.Path:
    """Build a release-shaped archive holding one fake ``promtool``.

    Returns
    -------
    pathlib.Path
        The archive path.
    """
    name = member or f"prometheus-{ensure_promtool.VERSION}.linux-amd64/promtool"
    payload = b"#!/bin/sh\necho fake promtool\n"
    path = directory / "release.tar.gz"
    with tarfile.open(path, "w:gz") as bundle:
        info = tarfile.TarInfo(name)
        info.size = len(payload)
        bundle.addfile(info, io.BytesIO(payload))
    return path


def _fetcher(archive: pathlib.Path) -> cabc.Callable[[str, pathlib.Path], None]:
    """Return a fetch function that copies ``archive`` instead of downloading.

    Returns
    -------
    callable
        The substitute for :func:`ensure_promtool.download`.
    """

    def fetch(_url: str, destination: pathlib.Path) -> None:
        """Place the prepared archive."""
        destination.write_bytes(archive.read_bytes())

    return fetch


def _pin(monkeypatch: pytest.MonkeyPatch, archive: pathlib.Path) -> None:
    """Pin the archive's digest as the expected one for amd64."""
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setitem(ensure_promtool.SHA256, "amd64", digest)


def test_a_verified_archive_installs_only_promtool(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The binary is extracted, executable and at the versioned path."""
    source = tmp_path / "source"
    source.mkdir()
    archive = _archive(source)
    _pin(monkeypatch, archive)

    path = ensure_promtool.ensure(tmp_path / "tools", "x86_64", _fetcher(archive))

    assert path == tmp_path / "tools" / ensure_promtool.VERSION / "promtool", (
        "the binary lands at the versioned path"
    )
    assert path.stat().st_mode & 0o111, "the binary is executable"
    assert [p.name for p in path.parent.iterdir()] == ["promtool"], (
        "no archive or scratch directory is left behind"
    )


def test_a_checksum_mismatch_installs_nothing(tmp_path: pathlib.Path) -> None:
    """A tampered archive is refused before extraction."""
    source = tmp_path / "source"
    source.mkdir()
    archive = _archive(source)

    with pytest.raises(ensure_promtool.PromtoolError, match="does not match"):
        ensure_promtool.ensure(tmp_path / "tools", "x86_64", _fetcher(archive))

    assert not (tmp_path / "tools" / ensure_promtool.VERSION / "promtool").exists(), (
        "nothing may be installed from an unverified archive"
    )


def test_an_archive_without_promtool_is_refused(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A verified archive of the wrong shape is still an error."""
    source = tmp_path / "source"
    source.mkdir()
    archive = _archive(source, member="elsewhere/promtool")
    _pin(monkeypatch, archive)

    with pytest.raises(ensure_promtool.PromtoolError, match="regular file"):
        ensure_promtool.ensure(tmp_path / "tools", "x86_64", _fetcher(archive))


def test_an_installed_binary_is_reused_without_fetching(tmp_path: pathlib.Path) -> None:
    """A second run makes no request."""
    installed = tmp_path / ensure_promtool.VERSION / "promtool"
    installed.parent.mkdir()
    installed.write_text("already here")

    def refuse(_url: str, _destination: pathlib.Path) -> None:
        """Fail if the installer tries to download."""
        pytest.fail("a present binary must not be downloaded again")

    assert ensure_promtool.ensure(tmp_path, "x86_64", refuse) == installed, (
        "expected ensure_promtool.ensure(tmp_path, 'x86_64', refuse) == installed"
    )


def test_an_unsupported_architecture_is_refused(tmp_path: pathlib.Path) -> None:
    """Only architectures with a pinned digest are installable."""
    with pytest.raises(ensure_promtool.PromtoolError, match="no promtool release"):
        ensure_promtool.ensure(tmp_path, "riscv64")


def test_every_supported_machine_has_a_pinned_digest() -> None:
    """The machine map and the digest table cannot drift apart."""
    assert set(ensure_promtool.MACHINES.values()) == set(ensure_promtool.SHA256), (
        "each architecture needs a digest"
    )
    assert all(len(digest) == 64 for digest in ensure_promtool.SHA256.values()), (
        "digests are SHA-256 hex"
    )


def test_main_reports_a_failure_as_one_line(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An unsupported host yields status 1 and no traceback."""
    monkeypatch.setattr(ensure_promtool.platform, "machine", lambda: "riscv64")

    assert ensure_promtool.main(["--directory", str(tmp_path)]) == 1, (
        "failure is exit status 1"
    )
    assert capsys.readouterr().err.startswith("ensure_promtool: no promtool release"), (
        "expected capsys.readouterr().err.startswith('ensure_promtool: no promtool release')"
    )
