"""Unit tests for the Python CodeRabbit installer module."""

from __future__ import annotations

import os
import stat
import sys
import typing as typ
from importlib.abc import Loader
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from zipfile import ZIP_DEFLATED, ZipFile

import coderabbit_installer_test_utils as installer_utils
import pytest
from coderabbit_installer_test_utils import (
    load_installer_module,
    loaded_installer_sibling,
)


def test_log_event_dataclass_formats_public_output() -> None:
    """LogEvent must render the public structured log format."""
    installer = load_installer_module()
    event = installer.LogEvent(
        timestamp="2026-05-26T12:00:00Z",
        stage="install",
        level="error",
        duration_ms=17,
        retry_count=2,
        message='quoted "line"\nslash\\part',
    )

    assert event.format() == (
        r"2026-05-26T12:00:00Z stage=install level=error "
        r'duration_ms=17 retry_count=2 message="quoted \"line\"\nslash\\part"'
    ), "Assertion condition failed"


def test_load_installer_module_removes_failed_import_from_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failed dynamic imports must not leave partial modules registered."""

    class FailingLoader(Loader):
        """Loader that always fails during module execution."""

        def exec_module(self, module: ModuleType) -> None:
            """Raise while executing the dynamically loaded module."""
            del module
            msg = "boom"
            raise RuntimeError(msg)

    spec_name = "coderabbit_install_failed"
    monkeypatch.setattr(
        installer_utils.importlib.util,
        "spec_from_file_location",
        lambda name, path: ModuleSpec(spec_name, FailingLoader()),
    )

    with pytest.raises(RuntimeError, match="boom"):
        installer_utils.load_installer_module()

    assert spec_name not in sys.modules, "Assertion condition failed"


class PatchedHome(typ.NamedTuple):
    """Loaded installer paired with the temporary home directory it sees."""

    installer: ModuleType
    home: Path


class TestExpandHomeDir:
    """Exercise the expand home dir contract."""

    @pytest.fixture
    def patched_home(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> PatchedHome:
        """Provide a loaded installer with HOME pointing at a temporary directory."""
        installer = load_installer_module()
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        return PatchedHome(installer, home)

    def test_expand_home_dir_resolves_owner_home(
        self, patched_home: PatchedHome
    ) -> None:
        """Owner home shorthand must resolve with pathlib."""
        installer, home = patched_home

        assert installer.expand_home_dir("~") == home.resolve(), (
            "Assertion condition failed"
        )
        assert installer.expand_home_dir("~/bin") == (home / "bin").resolve(), (
            "Assertion condition failed"
        )

    def test_expand_home_dir_uses_default_for_empty_path(
        self, patched_home: PatchedHome
    ) -> None:
        """Empty install paths must resolve to the default user-local bin dir."""
        installer, home = patched_home

        assert installer.expand_home_dir("") == (home / ".local/bin").resolve(), (
            "Assertion condition failed"
        )

    def test_expand_home_dir_resolves_named_user(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Named-user shorthand must resolve through pwd."""
        installer = load_installer_module()
        paths_module = loaded_installer_sibling("coderabbit_install_paths")
        user_home = tmp_path / "named user"
        user_home.mkdir()

        class UserEntry:
            """Minimal pwd entry exposing only the resolved home directory."""

            pw_dir = str(user_home)

        resolved_users: list[str] = []

        def fake_getpwnam(user: str) -> UserEntry:
            """Record the requested username and return the fake pwd entry."""
            resolved_users.append(user)
            return UserEntry()

        monkeypatch.setattr(paths_module.pwd, "getpwnam", fake_getpwnam)

        assert (
            installer.expand_home_dir("~someuser/.local/bin")
            == (user_home / ".local/bin").resolve()
        ), "Assertion condition failed"
        assert (
            installer.expand_home_dir("~someuser//cache")
            == (user_home / "cache").resolve()
        ), "Assertion condition failed"
        assert resolved_users == ["someuser", "someuser"], "Assertion condition failed"


def test_detect_platform_rejects_unsupported_architecture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unsupported machine values must raise InstallerError."""
    installer = load_installer_module()
    platform_module = loaded_installer_sibling("coderabbit_install_platform")
    monkeypatch.setattr(platform_module.platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform_module.platform, "machine", lambda: "mips")

    with pytest.raises(installer.InstallerError, match="unsupported architecture"):
        installer.detect_platform()


@pytest.mark.parametrize(
    ("channel", "download_url", "expected"),
    [
        ("nightly", "", "nightly"),
        ("stable", "https://example.test/nightly/releases", "stable"),
        (None, "https://example.test/nightly/releases", "nightly"),
        (None, "https://example.test/releases", "stable"),
    ],
)
def test_detect_channel_uses_override_or_download_url(
    channel: str | None,
    download_url: str,
    expected: str,
) -> None:
    """Channel detection must honour explicit overrides before URL inference."""
    installer = load_installer_module()

    assert (
        installer.detect_channel(channel=channel, download_url=download_url) == expected
    ), "Assertion condition failed"


class TestRunCommand:
    """Exercise the run_command contract."""

    def test_run_command_returns_captured_stdout_and_stderr(self) -> None:
        """run_command must return a typed CommandResult."""
        installer = load_installer_module()

        command = (sys.executable, "-c", "print('ok')")

        result = installer.run_command(command)

        assert result == installer.CommandResult(
            returncode=0,
            stdout="ok\n",
            stderr="",
            command=command,
        ), "Assertion condition failed"

    def test_run_command_reports_timeout_as_result(self) -> None:
        """run_command must return a typed result when commands time out."""
        installer = load_installer_module()
        command = (sys.executable, "-c", "import time; time.sleep(1)")

        result = installer.run_command(command, timeout=0.01)

        assert result.returncode == 124, "Assertion condition failed"
        assert result.timed_out is True, (
            "timeout must be distinguishable from a real status"
        )
        assert result.command == command, "Assertion condition failed"
        assert "timed out" in result.stderr, "Assertion condition failed"

    def test_run_command_reports_launch_failure_as_result(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """run_command must return a typed result when process launch fails."""
        installer = load_installer_module()
        command = ("/missing/coderabbit",)

        def raise_os_error(*args: object, **kwargs: object) -> None:
            """Simulate subprocess launch failure."""
            del args, kwargs
            msg = "cannot execute"
            raise OSError(msg)

        publish_module = loaded_installer_sibling("coderabbit_install_exec")
        monkeypatch.setattr(publish_module.subprocess, "run", raise_os_error)

        result = installer.run_command(command)

        assert result == installer.CommandResult(
            returncode=1,
            stdout="",
            stderr="cannot execute",
            command=command,
            started=False,
        ), "Assertion condition failed"


def test_no_color_presence_disables_error_colour(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Explicit colour configuration disables ANSI output."""
    installer = load_installer_module()

    installer.print_error("plain", use_colour=False)

    assert capsys.readouterr().err == "[ERROR] plain\n", "Assertion condition failed"


def test_parse_timeout_seconds_uses_default_for_invalid_values() -> None:
    """Timeout parsing must reject invalid or non-positive values."""
    installer = load_installer_module()

    assert installer.parse_timeout_seconds("not-a-number") == (
        installer.DEFAULT_TIMEOUT_SECONDS
    ), "Assertion condition failed"
    assert installer.parse_timeout_seconds("0") == installer.DEFAULT_TIMEOUT_SECONDS, (
        "Assertion condition failed"
    )
    assert (
        installer.parse_timeout_seconds("inf") == installer.DEFAULT_TIMEOUT_SECONDS
    ), "Assertion condition failed"
    assert (
        installer.parse_timeout_seconds("1e309") == installer.DEFAULT_TIMEOUT_SECONDS
    ), "Assertion condition failed"
    assert installer.parse_timeout_seconds("2.5") == pytest.approx(2.5), (
        "Assertion condition failed"
    )
    assert installer.parse_timeout_seconds("-5") == installer.DEFAULT_TIMEOUT_SECONDS, (
        "Assertion condition failed"
    )
    assert installer.parse_timeout_seconds("10") == pytest.approx(10.0), (
        "Assertion condition failed"
    )


class TestExtractArchive:
    """Exercise the extract archive contract."""

    def test_extract_archive_returns_executable_binary_path(
        self, tmp_path: Path
    ) -> None:
        """Archive extraction must return the embedded coderabbit binary."""
        installer = load_installer_module()
        archive_path = tmp_path / "coderabbit.zip"
        binary_path = tmp_path / "coderabbit"
        binary_path.write_text("#!/usr/bin/env sh\n", encoding="utf-8")
        binary_path.chmod(binary_path.stat().st_mode | stat.S_IXUSR)
        with ZipFile(archive_path, "w", ZIP_DEFLATED) as archive:
            archive.write(binary_path, "coderabbit")
        extract_dir = tmp_path / "extract"
        extract_dir.mkdir()

        extracted = installer.extract_archive(archive_path, extract_dir)

        assert extracted == extract_dir / "coderabbit", "Assertion condition failed"
        assert extracted.read_text(encoding="utf-8") == "#!/usr/bin/env sh\n", (
            "Assertion condition failed"
        )
        assert extracted.stat().st_mode & stat.S_IXUSR, "Assertion condition failed"

    @pytest.mark.parametrize(
        ("member_name", "escape_path"),
        [
            ("../../escape", "escape"),
            ("/etc/shadow", None),
            ("./../../escape", "escape"),
            ("..\\..\\escape", None),
        ],
    )
    def test_extract_archive_rejects_path_traversal(
        self,
        tmp_path: Path,
        member_name: str,
        escape_path: str | None,
    ) -> None:
        """Archive extraction must reject members that escape the temp directory."""
        installer = load_installer_module()
        archive_path = tmp_path / "coderabbit.zip"
        extract_dir = tmp_path / "extract"
        extract_dir.mkdir()
        with ZipFile(archive_path, "w", ZIP_DEFLATED) as archive:
            archive.writestr(member_name, "bad\n")

        with pytest.raises(installer.InstallerError, match="failed to extract"):
            installer.extract_archive(archive_path, extract_dir)

        if escape_path is not None:
            assert not (tmp_path / escape_path).exists(), "Assertion condition failed"
        assert not list(extract_dir.iterdir()), "Assertion condition failed"


def test_publish_binary_creates_relative_alias(tmp_path: Path) -> None:
    """Binary publication must create a sibling-relative cr symlink."""
    installer = load_installer_module()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    source = tmp_path / "coderabbit"
    source.write_text("#!/usr/bin/env sh\n", encoding="utf-8")

    installer.publish_binary(source, bin_dir)

    assert (bin_dir / "coderabbit").is_file(), "Assertion condition failed"
    assert os.access(bin_dir / "coderabbit", os.X_OK), "Assertion condition failed"
    assert (bin_dir / "cr").readlink() == Path("coderabbit"), (
        "Assertion condition failed"
    )
    assert (bin_dir / "coderabbit").read_text(encoding="utf-8") == source.read_text(
        encoding="utf-8"
    ), "Assertion condition failed"
