"""Tests for CodeRabbit installer directory preparation."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from coderabbit_installer_test_utils import load_installer_module


def _assert_prepare_observability(
    stderr: str,
    outcome: str,
    install_path: Path,
    exception_text: str = "",
) -> None:
    """Assert bounded directory-preparation telemetry and trace events."""
    telemetry = [
        line
        for line in stderr.splitlines()
        if line.startswith("telemetry=installer stage=prepare ")
    ]
    spans = [
        line
        for line in stderr.splitlines()
        if line.startswith("trace=installer span=prepare ")
    ]

    assert len(telemetry) == len(spans) == 2, (
        "directory preparation must emit one start and one completion event"
    )
    assert telemetry[0] == (
        "telemetry=installer stage=prepare outcome=start duration_ms=0 retry_count=0"
    ), "directory preparation telemetry must start with bounded labels"
    assert re.fullmatch(
        rf"telemetry=installer stage=prepare outcome={outcome} "
        r"duration_ms=\d+ retry_count=0",
        telemetry[1],
    ), "directory preparation telemetry must include its bounded outcome and duration"
    assert spans[0] == (
        "trace=installer span=prepare lifecycle=start outcome=start "
        "duration_ms=0 retry_count=0"
    ), "directory preparation span must start with bounded labels"
    assert re.fullmatch(
        rf"trace=installer span=prepare lifecycle=finish outcome={outcome} "
        r"duration_ms=\d+ retry_count=0",
        spans[1],
    ), "directory preparation span must include its bounded outcome and duration"
    observability = "\n".join([*telemetry, *spans])
    assert str(install_path) not in observability, (
        "directory preparation telemetry must not include the install path"
    )
    if exception_text:
        assert exception_text not in observability, (
            "directory preparation output must not include the exception text"
        )


def test_main_reports_install_directory_creation_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Install directory creation errors must become structured failures."""
    installer = load_installer_module()

    class FailingInstallDir:
        """Path-like install directory that fails during creation."""

        def is_dir(self) -> bool:
            """Report that the path is not already a directory."""
            return False

        def exists(self) -> bool:
            """Report that the path does not exist before creation."""
            return False

        def mkdir(self, parents: bool, exist_ok: bool) -> None:
            """Raise the directory creation failure under test."""
            del parents, exist_ok
            msg = "denied"
            raise PermissionError(msg)

        def __str__(self) -> str:
            """Return the path text used in installer diagnostics."""
            return "/blocked/bin"

    monkeypatch.setattr(installer, "detect_platform", lambda: ("linux", "x64"))
    monkeypatch.setattr(installer, "check_required_tools", lambda: None)
    monkeypatch.setattr(installer, "expand_home_dir", lambda path: FailingInstallDir())
    monkeypatch.setattr(installer, "print_logo_art", lambda **kwargs: None)

    assert installer.main() == 1, (
        "installer must return failure when install-directory creation fails"
    )
    assert "stage=install level=error" in capsys.readouterr().err, (
        "installer must log install-directory creation failure as an install error"
    )


def test_prepare_install_dir_accepts_concurrent_creation(tmp_path: Path) -> None:
    """Directory creation by a concurrent installer must remain valid."""
    installer = load_installer_module()
    install_dir = tmp_path / "home/.local/bin"
    mkdir_calls: list[tuple[bool, bool]] = []

    class ConcurrentlyCreatedInstallDir:
        """Expose the interleaving where another process creates the directory."""

        def is_dir(self) -> bool:
            """Create the directory after returning the initial stale result."""
            install_dir.mkdir(parents=True)
            return False

        def exists(self) -> bool:
            """Report the directory created after the initial observation."""
            return install_dir.exists()

        def mkdir(self, parents: bool, exist_ok: bool) -> None:
            """Delegate directory creation to the real temporary path."""
            mkdir_calls.append((parents, exist_ok))
            install_dir.mkdir(parents=parents, exist_ok=exist_ok)

        def __str__(self) -> str:
            """Return the install path used in diagnostics."""
            return str(install_dir)

    installer._prepare_install_dir(ConcurrentlyCreatedInstallDir())

    assert mkdir_calls == [(True, True)], "installer did not attempt directory creation"
    assert install_dir.is_dir(), "concurrent directory creation did not complete"


def test_prepare_install_dir_chains_file_collision() -> None:
    """A file collision must remain available as the installer error cause."""
    installer = load_installer_module()
    original_error = FileExistsError("occupied")

    class CollidingInstallDir:
        """Path-like install directory that collides during creation."""

        def is_dir(self) -> bool:
            """Report that the path is not already a directory."""
            return False

        def mkdir(self, parents: bool, exist_ok: bool) -> None:
            """Raise the file collision under test."""
            del parents, exist_ok
            raise original_error

        def __str__(self) -> str:
            """Return the install path used in diagnostics."""
            return "/occupied/bin"

    with pytest.raises(
        installer.InstallerError,
        match="Install directory path exists but is not a directory: /occupied/bin",
    ) as exc_info:
        installer._prepare_install_dir(CollidingInstallDir())

    assert exc_info.value.__cause__ is original_error, (
        "installer must preserve the file-collision error as the cause"
    )


def test_prepare_install_dir_emits_success_telemetry(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Successful preparation must emit bounded duration telemetry."""
    installer = load_installer_module()
    install_dir = tmp_path / "home/.local/bin"

    installer._prepare_install_dir(install_dir)

    _assert_prepare_observability(capsys.readouterr().err, "success", install_dir)


def test_prepare_install_dir_emits_conflict_telemetry(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """File collisions must emit bounded conflict telemetry."""
    installer = load_installer_module()
    install_path = tmp_path / "occupied"
    install_path.write_text("occupied", encoding="utf-8")

    with pytest.raises(installer.InstallerError):
        installer._prepare_install_dir(install_path)

    _assert_prepare_observability(
        capsys.readouterr().err,
        "conflict",
        install_path,
        "File exists",
    )


def test_prepare_install_dir_emits_failure_telemetry(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Creation failures must emit bounded failure telemetry."""
    installer = load_installer_module()
    install_path = tmp_path / "blocked"

    class FailingInstallDir:
        """Path-like install directory that raises an operating-system error."""

        def is_dir(self) -> bool:
            """Report that the install directory does not exist."""
            return False

        def mkdir(self, parents: bool, exist_ok: bool) -> None:
            """Raise the directory-creation failure under test."""
            del parents, exist_ok
            msg = "denied"
            raise PermissionError(msg)

        def __str__(self) -> str:
            """Return the install path used in diagnostics."""
            return str(install_path)

    with pytest.raises(installer.InstallerError):
        installer._prepare_install_dir(FailingInstallDir())

    _assert_prepare_observability(
        capsys.readouterr().err,
        "failure",
        install_path,
        "denied",
    )
