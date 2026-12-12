"""Cleanup-failure tests for CodeRabbit CLI verification.

Verification stages a copy in the install directory and removes it afterwards.
These tests cover failures in that cleanup path: a staging error whose cleanup
also fails, a verification failure whose cleanup fails, operator-visible
warnings, and the verify lifecycle closing when staging raises.
"""

from __future__ import annotations

import importlib
import re
import stat
from pathlib import Path

import pytest
from coderabbit_installer_test_utils import (
    load_installer_module,
    loaded_installer_sibling,
    write_release_fixture,
)


def test_cleanup_failure_preserves_the_verification_error(
    tmp_path: Path,
) -> None:
    """A failing staging cleanup must not replace the verification error."""
    installer = load_installer_module()
    source = tmp_path / "source"
    source.write_text(
        '#!/bin/sh\nif [ "${1:-}" = "-V" ]; then\n'
        '  printf "rejected binary\\n" >&2\n  exit 3\nfi\nexit 0\n',
        encoding="utf-8",
    )
    install_dir = tmp_path / "install"
    install_dir.mkdir()

    def stage(binary_path: Path, bin_dir: Path) -> Path:
        """Return a directory so removing it during cleanup fails."""
        del binary_path
        staging_path = bin_dir / ".coderabbit.verify.blocked"
        staging_path.mkdir()
        return staging_path

    with pytest.raises(installer.InstallerError) as exc_info:
        installer.verify_installation(install_dir, binary_path=source, stage=stage)

    error = exc_info.value
    assert getattr(error, "returncode", None) is None, (
        "executing a directory has no real exit status"
    )
    assert "command did not start" in getattr(error, "diagnostic", ""), (
        "the verification diagnostic must survive a cleanup failure"
    )


def test_cleanup_failure_preserves_a_real_verification_status(
    tmp_path: Path,
) -> None:
    """A real exit status and diagnostic must survive a cleanup failure."""
    installer = load_installer_module()
    source = tmp_path / "source"
    source.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    install_dir = tmp_path / "install"
    install_dir.mkdir()

    def runner(command: tuple[str, ...]) -> object:
        """Return a real non-zero verification result."""
        return installer.CommandResult(3, "", "rejected binary", command)

    def stage(binary_path: Path, bin_dir: Path) -> Path:
        """Return a directory so removing it during cleanup fails."""
        del binary_path
        staging_path = bin_dir / ".coderabbit.verify.blocked"
        staging_path.mkdir()
        return staging_path

    with pytest.raises(installer.InstallerError) as exc_info:
        installer.verify_installation(
            install_dir, binary_path=source, runner=runner, stage=stage
        )

    error = exc_info.value
    assert getattr(error, "returncode", None) == 3, (
        "a real verification status must survive a cleanup failure"
    )
    diagnostic = getattr(error, "diagnostic", "")
    assert "rejected binary" in diagnostic, (
        "the command diagnostic must survive a cleanup failure"
    )
    assert "Could not remove verification staging file" in diagnostic, (
        "the cleanup failure must be reported alongside the diagnostic"
    )


def test_staging_failure_reports_a_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A staging failure must surface a cleanup failure in its message."""
    load_installer_module()
    staging_module = loaded_installer_sibling("coderabbit_install_staging")
    source = tmp_path / "source"
    source.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    install_dir = tmp_path / "install"
    install_dir.mkdir()

    def fail_chmod(self: Path, mode: int, **kwargs: object) -> None:
        """Fail the chmod that makes the staging copy executable."""
        del mode, kwargs
        msg = "chmod denied"
        raise OSError(msg)

    def fail_unlink(self: Path, *, missing_ok: bool = False) -> None:
        """Fail the cleanup unlink as well."""
        del missing_ok
        msg = "unlink denied"
        raise OSError(msg)

    monkeypatch.setattr(Path, "chmod", fail_chmod)
    monkeypatch.setattr(Path, "unlink", fail_unlink)

    with pytest.raises(OSError, match="chmod denied") as exc_info:
        staging_module.stage_verified_binary(source, install_dir)

    assert "Could not remove verification staging file" in str(exc_info.value), (
        "the cleanup failure must accompany the staging error"
    )


def test_verification_cleanup_warning_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The orchestration boundary must print a cleanup warning."""
    installer = load_installer_module()
    verify_module = loaded_installer_sibling("coderabbit_install_verify")
    source = tmp_path / "source"
    source.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    def runner(command: tuple[str, ...]) -> object:
        """Return a real non-zero verification result."""
        return installer.CommandResult(3, "", "rejected binary", command)

    def stage(binary_path: Path, bin_dir: Path) -> Path:
        """Return a directory so removing it during cleanup fails."""
        del binary_path
        staging_path = bin_dir / ".coderabbit.verify.blocked"
        staging_path.mkdir()
        return staging_path

    monkeypatch.setattr(verify_module, "run_command", runner)
    monkeypatch.setattr(verify_module, "stage_verified_binary", stage)

    with pytest.raises(installer.InstallerError):
        installer._verify_and_report(tmp_path, source)

    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "rejected binary" in output, "the command diagnostic must be reported"
    assert "Could not remove verification staging file" in output, (
        "the cleanup warning must be reported"
    )


def test_verify_staging_error_closes_the_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A staging error must close the verify lifecycle with a failure."""
    installer = load_installer_module()
    verify_module = loaded_installer_sibling("coderabbit_install_verify")
    source = tmp_path / "source"
    source.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    def fail_stage(binary_path: Path, bin_dir: Path) -> Path:
        """Fail the staging copy before any command runs."""
        del binary_path, bin_dir
        msg = "copy denied"
        raise OSError(msg)

    monkeypatch.setattr(verify_module, "stage_verified_binary", fail_stage)

    with pytest.raises(OSError, match="copy denied"):
        installer._verify_and_report(tmp_path, source)

    stderr = capsys.readouterr().err
    assert re.search(
        r"trace=installer span=verify lifecycle=finish outcome=failure "
        r"duration_ms=\d+ retry_count=0",
        stderr,
    ), "a staging error must close the verify lifecycle with a failure"


def _failed_release_fixture(release_root: Path) -> None:
    """Write a release whose binary rejects ``-V`` verification."""
    write_release_fixture(
        release_root,
        version="v0.0.0-staging-failure",
        executable_mode=stat.S_IXUSR,
        script=(
            "#!/bin/sh\n"
            'if [ "${1:-}" = "-V" ]; then\n'
            '  printf "rejected binary\\n" >&2\n'
            "  exit 3\n"
            "fi\n"
            "exit 0\n"
        ),
    )


def _fail_staging_filesystem(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail chmod and unlink only for verification staging paths."""
    original_chmod = Path.chmod
    original_unlink = Path.unlink

    def chmod(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        """Fail chmod for the staging copy and pass everything else through."""
        if self.name.startswith(".coderabbit.verify."):
            msg = "chmod denied"
            raise OSError(msg)
        original_chmod(self, mode, follow_symlinks=follow_symlinks)

    def unlink(self: Path, *, missing_ok: bool = False) -> None:
        """Fail unlink for the staging copy and pass everything else through."""
        if self.name.startswith(".coderabbit.verify."):
            msg = "unlink denied"
            raise OSError(msg)
        original_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "chmod", chmod)
    monkeypatch.setattr(Path, "unlink", unlink)


def test_staging_failure_reaches_the_ansible_failure_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A staging and cleanup failure must survive install_cli mapping."""
    installer = load_installer_module()
    failure_module = importlib.import_module(
        "ansible_collections.df12.agent_configs.plugins.module_utils."
        "coderabbit_install_failure"
    )
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    _failed_release_fixture(release_root)
    installer._prepare_install_dir(install_dir)
    _fail_staging_filesystem(monkeypatch)

    with pytest.raises(installer.InstallerError) as exc_info:
        installer.install_cli(
            install_dir,
            ("linux", "x64"),
            config=installer.InstallConfig(
                base_url=release_root.as_uri(),
                max_attempts=1,
                timeout_seconds=30.0,
                use_colour=False,
            ),
        )

    message = str(exc_info.value)
    assert "chmod denied" in message, "the staging error must be preserved"
    assert "Could not remove verification staging file" in message, (
        "the cleanup warning must be preserved"
    )
    payload = failure_module.install_failure_fields(exc_info.value)
    assert "chmod denied" in str(payload["msg"]), (
        "the Ansible failure message must include the staging error"
    )
    assert "Could not remove verification staging file" in str(payload["msg"]), (
        "the Ansible failure message must include the cleanup warning"
    )


def test_staging_failure_is_printed_by_the_standalone_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The standalone installer must print the staging and cleanup details."""
    installer = load_installer_module()
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    _failed_release_fixture(release_root)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("CODERABBIT_DOWNLOAD_URL", release_root.as_uri())
    monkeypatch.setenv("CODERABBIT_DOWNLOAD_RETRIES", "1")
    monkeypatch.setenv("CODERABBIT_INSTALL_DIR", str(install_dir))
    _fail_staging_filesystem(monkeypatch)

    assert installer.main() == 1, "the standalone installer must report failure"

    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "chmod denied" in output, "the staging error must be printed"
    assert "Could not remove verification staging file" in output, (
        "the cleanup warning must be printed"
    )
