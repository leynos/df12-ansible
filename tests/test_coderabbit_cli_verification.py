"""Failure-path tests for CodeRabbit CLI verification.

The installer verifies the published binary with ``coderabbit -V``. These
tests cover the two failure shapes that report no real process status — a
command that cannot start and a command that times out — and the removal of
the unverified artefact so a retry cannot treat it as installed.
"""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from coderabbit_installer_test_utils import (
    load_installer_module,
    loaded_installer_sibling,
    write_default_release_fixture,
    write_release_fixture,
)


def test_verify_installation_fails_when_binary_cannot_execute(
    tmp_path: Path,
) -> None:
    """Verification must fail the install when exec fails."""
    installer = load_installer_module()
    binary = tmp_path / "coderabbit"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")

    def runner(command: tuple[str, ...]) -> object:
        """Return the launch-failure shape the command adapter produces."""
        return installer.CommandResult(
            returncode=1,
            stdout="",
            stderr="exec format error",
            command=command,
            started=False,
        )

    with pytest.raises(installer.InstallerError) as exc_info:
        installer.verify_installation(tmp_path, runner=runner)

    error = exc_info.value
    assert getattr(error, "returncode", None) is None, (
        "a command that never started has no real exit status"
    )
    diagnostic = getattr(error, "diagnostic", "")
    assert "command did not start" in diagnostic, (
        "verification failure must name the launch failure"
    )
    assert "exec format error" in diagnostic, (
        "verification failure must carry bounded command output"
    )
    assert binary.exists(), (
        "verification must not delete an artefact it did not publish"
    )


def test_verify_installation_reports_a_timeout_without_an_exit_status(
    tmp_path: Path,
) -> None:
    """A timed-out verification must not report a synthetic exit status."""
    installer = load_installer_module()

    def runner(command: tuple[str, ...]) -> object:
        """Return the timeout shape the command adapter produces."""
        return installer.CommandResult(
            returncode=124,
            stdout="",
            stderr="command timed out after 30s",
            command=command,
            timed_out=True,
        )

    with pytest.raises(installer.InstallerError) as exc_info:
        installer.verify_installation(tmp_path, runner=runner)

    error = exc_info.value
    assert getattr(error, "returncode", None) is None, (
        "a timed-out command has no real exit status"
    )
    assert "command timed out" in getattr(error, "diagnostic", ""), (
        "verification failure must name the timeout"
    )


def _failed_release_fixture(release_root: Path) -> None:
    """Write a release fixture whose binary rejects ``-V`` verification."""
    write_release_fixture(
        release_root,
        version="v0.0.0-failed-verify",
        executable_mode=stat.S_IXUSR,
        script=(
            "#!/bin/sh\n"
            'if [ "${1:-}" = "-V" ]; then\n'
            '  printf "unsupported binary format\\n" >&2\n'
            "  exit 3\n"
            "fi\n"
            "exit 0\n"
        ),
    )


def test_install_cli_does_not_publish_a_binary_that_fails_verification(
    tmp_path: Path,
) -> None:
    """A verification failure must leave the install directory untouched."""
    installer = load_installer_module()
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    _failed_release_fixture(release_root)
    installer._prepare_install_dir(install_dir)

    with pytest.raises(installer.InstallerError):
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

    assert not (install_dir / "coderabbit").exists(), (
        "an unverified binary must never be published"
    )
    assert not (install_dir / "cr").exists(), (
        "an alias must never be published for an unverified binary"
    )


def test_failed_verification_preserves_an_existing_installation(
    tmp_path: Path,
) -> None:
    """A failed install must not disturb a binary another run published."""
    installer = load_installer_module()
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    _failed_release_fixture(release_root)
    installer._prepare_install_dir(install_dir)
    existing = install_dir / "coderabbit"
    original = "#!/bin/sh\nprintf 'original\\n'\nexit 0\n"
    existing.write_text(original, encoding="utf-8")
    existing.chmod(existing.stat().st_mode | 0o100)
    alias = install_dir / "cr"
    alias.symlink_to("coderabbit")

    with pytest.raises(installer.InstallerError):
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

    assert existing.is_file(), "a failed install must not delete a published binary"
    assert existing.read_text(encoding="utf-8") == original, (
        "a failed install must not overwrite a published binary"
    )
    assert alias.is_symlink(), "a failed install must not delete a published alias"
    assert alias.resolve() == existing, (
        "a failed install must not retarget a published alias"
    )


def test_install_cli_verifies_an_archive_without_executable_bits(
    tmp_path: Path,
) -> None:
    """Verification must not depend on the archive's executable mode bits."""
    installer = load_installer_module()
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    write_release_fixture(
        release_root,
        version="v0.0.0-no-exec-bits",
        executable_mode=0,
        script='#!/bin/sh\nif [ "${1:-}" = "-V" ]; then echo ok; fi\nexit 0\n',
    )
    installer._prepare_install_dir(install_dir)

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

    assert (install_dir / "coderabbit").stat().st_mode & 0o100, (
        "the published binary must be executable even when the archive lacked bits"
    )


def test_install_cli_verifies_on_the_install_filesystem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verification must execute a staged copy under the install directory."""
    installer = load_installer_module()
    verify_module = loaded_installer_sibling("coderabbit_install_verify")
    release_root = tmp_path / "releases"
    install_dir = tmp_path / "home/.local/bin"
    write_default_release_fixture(release_root)
    installer._prepare_install_dir(install_dir)
    executed: list[Path] = []

    def record(command: tuple[str, ...]) -> object:
        """Record the executable path and report a successful verification."""
        executed.append(Path(command[0]))
        return installer.CommandResult(0, "", "", command)

    monkeypatch.setattr(verify_module, "run_command", record)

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

    assert executed, "install_cli must execute a verification command"
    assert executed[0].parent.resolve() == install_dir.resolve(), (
        "verification must execute a staged copy under the install directory"
    )
    assert not list(install_dir.glob(".coderabbit.verify.*")), (
        "verification must remove its staging copy"
    )


def test_stage_verified_binary_removes_a_partial_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A staging failure must not leave a partial copy behind."""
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

    monkeypatch.setattr(Path, "chmod", fail_chmod)

    with pytest.raises(OSError, match="chmod denied"):
        staging_module.stage_verified_binary(source, install_dir)

    leftovers = list(install_dir.glob(".coderabbit.verify.*"))
    assert not leftovers, f"staging failure left artefacts: {leftovers!r}"
