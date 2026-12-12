"""Portability and host-boundary tests for the Python CodeRabbit installer."""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

import pytest
from coderabbit_installer_test_utils import (
    load_installer_module,
    loaded_installer_sibling,
    run_installer,
)

if typ.TYPE_CHECKING:
    from types import ModuleType


def test_expand_home_dir_reports_pwd_lookup_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Named-user home expansion must fail when pwd cannot resolve the user."""
    installer = load_installer_module()
    paths_module = loaded_installer_sibling("coderabbit_install_paths")

    def fake_getpwnam(user_name: str) -> object:
        """Simulate pwd lookup failure for any requested user."""
        del user_name
        raise KeyError

    monkeypatch.setattr(paths_module.pwd, "getpwnam", fake_getpwnam)

    with pytest.raises(ValueError, match="Could not resolve home directory"):
        installer.expand_home_dir("~missing-user/.local/bin")


class TestPlatformDetection:
    """Exercise the platform detection contract."""

    @pytest.mark.parametrize(
        ("system_name", "machine", "expected"),
        [
            ("Linux", "x86_64", ("linux", "x64")),
            ("Linux", "aarch64", ("linux", "arm64")),
            ("Darwin", "AMD64", ("darwin", "x64")),
            ("Darwin", "arm64", ("darwin", "arm64")),
        ],
    )
    def test_detect_platform_maps_supported_platforms(
        self,
        monkeypatch: pytest.MonkeyPatch,
        system_name: str,
        machine: str,
        expected: tuple[str, str],
    ) -> None:
        """Supported OS and architecture values must map to release names."""
        installer = load_installer_module()
        platform_module = loaded_installer_sibling("coderabbit_install_platform")
        monkeypatch.setattr(platform_module.platform, "system", lambda: system_name)
        monkeypatch.setattr(platform_module.platform, "machine", lambda: machine)

        assert installer.detect_platform() == expected, (
            f"expected platform mapping for system={system_name} machine={machine}"
        )

    @pytest.mark.parametrize(
        "platform_case",
        [
            ("Plan9", "x86_64", "unsupported operating system: plan9"),
            ("Linux", "sparc", "unsupported architecture: sparc"),
        ],
    )
    def test_unsupported_platform_or_architecture_logs_structured_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        platform_case: tuple[str, str, str],
    ) -> None:
        """Unsupported OS or architecture must emit structured diagnostics."""
        system_name, machine, expected_message = platform_case
        installer = load_installer_module()
        platform_module = loaded_installer_sibling("coderabbit_install_platform")
        monkeypatch.setattr(platform_module.platform, "system", lambda: system_name)
        monkeypatch.setattr(platform_module.platform, "machine", lambda: machine)

        with pytest.raises(installer.InstallerError):
            installer.detect_platform()

        assert (
            r"stage=platform level=error duration_ms=0 retry_count=0 "
            f'message="{expected_message}"' in capsys.readouterr().err
        ), f"missing structured platform error for {expected_message}"


def test_log_event_escapes_special_characters(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Structured logging must keep control characters and slashes escaped."""
    installer = load_installer_module()

    installer.log_event(
        "install",
        "error",
        'quoted "line"\ncarriage\rslash\\part',
        installer.LogMetrics(duration_ms=17, retry_count=2),
    )

    line = capsys.readouterr().err.strip()
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z ", line), (
        "structured log line must start with a UTC timestamp"
    )
    assert (
        r"stage=install level=error duration_ms=17 retry_count=2 "
        r'message="quoted \"line\"\ncarriage\rslash\\part"' in line
    ), "structured log line must escape quotes, newlines, carriage returns, and slashes"


class PublishStaging(typ.NamedTuple):
    """Loaded installer with a source binary and an empty bin directory."""

    installer: ModuleType
    binary_path: Path
    bin_dir: Path


@pytest.fixture
def publish_staging(tmp_path: Path) -> PublishStaging:
    """Provide a loaded installer, source binary, and empty bin directory."""
    installer = load_installer_module()
    binary_path = tmp_path / "coderabbit-source"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    binary_path.write_text("binary\n", encoding="utf-8")
    return PublishStaging(installer, binary_path, bin_dir)


class TestPublishBinary:
    """Exercise the publish binary contract."""

    def test_publish_binary_logs_and_removes_staged_paths(
        self,
        publish_staging: PublishStaging,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Publication failures must clean this process's staging paths."""
        installer, binary_path, bin_dir = publish_staging
        (bin_dir / "coderabbit").mkdir()
        install_tmp_path = bin_dir / f".coderabbit.{installer.os.getpid()}"
        alias_tmp_path = bin_dir / f".cr.{installer.os.getpid()}"
        install_tmp_path.write_text("staged binary\n", encoding="utf-8")
        alias_tmp_path.write_text("staged alias\n", encoding="utf-8")

        with pytest.raises(installer.InstallerError):
            installer.publish_binary(binary_path, bin_dir)

        assert not install_tmp_path.exists(), "install staging path should be removed"
        assert not alias_tmp_path.exists(), "alias staging path should be removed"
        assert "stage=install level=error" in capsys.readouterr().err, (
            "publish failure should emit an install-stage error log"
        )

    def test_publish_binary_removes_stale_staging_directories(
        self, publish_staging: PublishStaging
    ) -> None:
        """Stale staging directories must not abort publish cleanup."""
        installer, binary_path, bin_dir = publish_staging
        install_tmp_path = bin_dir / f".coderabbit.{installer.os.getpid()}"
        alias_tmp_path = bin_dir / f".cr.{installer.os.getpid()}"
        install_tmp_path.mkdir()
        alias_tmp_path.mkdir()
        (install_tmp_path / "stale").write_text("old\n", encoding="utf-8")
        (alias_tmp_path / "stale").write_text("old\n", encoding="utf-8")

        installer.publish_binary(binary_path, bin_dir)

        assert not install_tmp_path.exists(), (
            "stale binary staging directory should be removed"
        )
        assert not alias_tmp_path.exists(), (
            "stale alias staging directory should be removed"
        )
        assert (bin_dir / "coderabbit").read_text(encoding="utf-8") == "binary\n", (
            "published binary should contain the staged source content"
        )
        assert (bin_dir / "cr").readlink() == Path("coderabbit"), (
            "published alias should point at coderabbit"
        )

    def test_publish_binary_preserves_existing_binary_when_alias_staging_fails(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Publish must not replace the binary until all staging paths are ready."""
        installer = load_installer_module()
        binary_path = tmp_path / "coderabbit-source"
        bin_dir = tmp_path / "bin"
        install_path = bin_dir / "coderabbit"
        alias_path = bin_dir / "cr"
        bin_dir.mkdir()
        binary_path.write_text("new binary\n", encoding="utf-8")
        install_path.write_text("old binary\n", encoding="utf-8")
        alias_path.symlink_to("coderabbit")

        def fail_symlink(self: Path, target: str) -> None:
            """Simulate failure while publishing the alias staging symlink."""
            del target
            msg = f"alias staging failed at {self}"
            raise OSError(msg)

        monkeypatch.setattr(Path, "symlink_to", fail_symlink)

        with pytest.raises(
            installer.InstallerError,
            match="could not publish CodeRabbit CLI binary and alias",
        ):
            installer.publish_binary(binary_path, bin_dir)

        stderr = capsys.readouterr().err
        assert (
            'message="could not publish CodeRabbit CLI binary and alias"' in stderr
        ), "publish failure should log the bounded public error message"
        assert "alias staging failed" not in stderr, (
            "publish failure stderr must not include raw OSError text"
        )
        assert str(bin_dir) not in stderr, (
            "publish failure stderr must not include install directories"
        )
        assert install_path.read_text(encoding="utf-8") == "old binary\n", (
            "existing binary should remain unchanged after alias staging failure"
        )
        assert alias_path.readlink() == Path("coderabbit"), (
            "existing alias should remain unchanged after alias staging failure"
        )


class TestRequiredTools:
    """Exercise the required tools contract."""

    def test_missing_required_tools_logs_structured_error(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Missing git must be reported as a structured tools-stage error."""
        installer = load_installer_module()
        platform_module = loaded_installer_sibling("coderabbit_install_platform")
        checked_tools: list[str] = []

        def missing_tool(tool: str) -> None:
            """Record requested tool lookups while reporting each as missing."""
            checked_tools.append(tool)

        monkeypatch.setattr(platform_module.shutil, "which", missing_tool)

        with pytest.raises(installer.InstallerError):
            installer.check_required_tools()

        captured = capsys.readouterr().err
        assert (
            r"stage=tools level=error duration_ms=0 retry_count=0 "
            r'message="missing required tools: git"' in captured
        ), "missing structured tools-stage error for git"
        assert "Missing required tools:" in captured, (
            "human-readable missing-tools output missing"
        )
        assert "git" in checked_tools, "git should be checked as a required tool"

    def test_installer_reports_missing_git_as_structured_event(
        self, tmp_path: Path
    ) -> None:
        """The process entry point must fail clearly when git is unavailable."""
        tool_dir = tmp_path / "tools"
        tool_dir.mkdir()

        result = run_installer(
            tmp_path,
            tmp_path / "releases",
            {"PATH": str(tool_dir)},
        )

        assert result.returncode != 0, result.stdout + result.stderr
        assert (
            r"stage=tools level=error duration_ms=0 retry_count=0 "
            r'message="missing required tools: git"' in result.stderr
        ), "installer process should report missing git as structured stderr"
